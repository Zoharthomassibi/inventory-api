import os
from datetime import datetime
from fastapi import FastAPI, Depends, HTTPException, Query, Header
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session
from sqlalchemy import func, text
from sse_starlette.sse import EventSourceResponse
import asyncio

from database import engine, get_db, SessionLocal
from models import Base, Product, Order, OrderItem, StockMovement, Warehouse
from schemas import (
    ProductCreate, ProductOut, OrderCreate, OrderOut, StatusUpdate
)

Base.metadata.create_all(bind=engine)

app = FastAPI(
    title="Inventory & Order Management API",
    description="Transactional inventory API with PostgreSQL, atomic stock decrement, analytics, and SSE alerts.",
    version="1.0.0",
)

API_KEY = os.getenv("API_KEY", "dev-key-change-me")

VALID_TRANSITIONS = {
    "pending": {"shipped", "cancelled"},
    "shipped": {"delivered"},
    "delivered": set(),
    "cancelled": set(),
}


def verify_key(x_api_key: str = Header(None)):
    if x_api_key != API_KEY:
        raise HTTPException(status_code=401, detail="Invalid API key")
    return True


# ---------------- System ----------------
@app.get("/health", tags=["system"])
def health():
    return {"status": "ok", "timestamp": datetime.utcnow().isoformat()}


@app.get("/api/summary", tags=["system"])
def summary(db: Session = Depends(get_db)):
    total_products = db.query(Product).count()
    total_orders = db.query(Order).count()
    total_warehouses = db.query(Warehouse).count()
    low_stock = db.query(Product).filter(Product.stock_qty <= Product.reorder_threshold).count()
    revenue = db.query(func.coalesce(func.sum(OrderItem.qty * OrderItem.unit_price), 0)).scalar()
    profit = db.query(func.coalesce(func.sum(OrderItem.qty * (OrderItem.unit_price - Product.cost)), 0))\
        .join(Product, Product.id == OrderItem.product_id).scalar()
    return {
        "total_products": total_products,
        "total_orders": total_orders,
        "total_warehouses": total_warehouses,
        "low_stock_count": low_stock,
        "total_revenue": float(revenue or 0),
        "total_profit": float(profit or 0),
    }


@app.get("/api/orders", tags=["orders"])
def list_orders(db: Session = Depends(get_db)):
    orders = db.query(Order).order_by(Order.id.desc()).limit(20).all()
    return [
        {
            "id": o.id,
            "customer_id": o.customer_id,
            "status": o.status,
            "created_at": o.created_at.isoformat(),
            "items": [{"product_id": i.product_id, "qty": i.qty, "unit_price": i.unit_price} for i in o.items],
        }
        for o in orders
    ]


# ---------------- Products ----------------
@app.post("/products", response_model=ProductOut, status_code=201, tags=["products"])
def create_product(p: ProductCreate, db: Session = Depends(get_db), _: bool = Depends(verify_key)):
    if db.query(Product).filter(Product.sku == p.sku).first():
        raise HTTPException(400, "SKU already exists")
    prod = Product(**p.model_dump())
    db.add(prod)
    db.commit()
    db.refresh(prod)
    return prod


@app.get("/products", response_model=list[ProductOut], tags=["products"])
def list_products(low_stock: bool = Query(False), db: Session = Depends(get_db)):
    q = db.query(Product)
    if low_stock:
        q = q.filter(Product.stock_qty <= Product.reorder_threshold)
    return q.all()


# ---------------- Orders ----------------
@app.post("/orders", response_model=OrderOut, status_code=201, tags=["orders"])
def create_order(o: OrderCreate, db: Session = Depends(get_db), _: bool = Depends(verify_key)):
    if not o.items:
        raise HTTPException(400, "Order must have at least one item")

    order = Order(customer_id=o.customer_id, status="pending")
    db.add(order)
    db.flush()

    try:
        for item in o.items:
            prod = db.query(Product).filter(Product.id == item.product_id).with_for_update().first()
            if not prod:
                raise HTTPException(404, f"Product {item.product_id} not found")
            if prod.stock_qty < item.qty:
                raise HTTPException(400, f"Insufficient stock for {prod.sku}")

            prod.stock_qty -= item.qty
            db.add(OrderItem(
                order_id=order.id,
                product_id=prod.id,
                qty=item.qty,
                unit_price=prod.price,
            ))
            db.add(StockMovement(
                product_id=prod.id,
                delta=-item.qty,
                reason=f"order#{order.id}",
            ))
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(500, f"Order failed: {e}")

    db.refresh(order)
    return order


@app.patch("/orders/{order_id}/status", response_model=OrderOut, tags=["orders"])
def update_status(order_id: int, body: StatusUpdate, db: Session = Depends(get_db), _: bool = Depends(verify_key)):
    order = db.query(Order).filter(Order.id == order_id).first()
    if not order:
        raise HTTPException(404, "Order not found")
    if body.status not in VALID_TRANSITIONS.get(order.status, set()):
        raise HTTPException(400, f"Cannot transition {order.status} -> {body.status}")
    order.status = body.status
    db.commit()
    db.refresh(order)
    return order


# ---------------- Analytics ----------------
@app.get("/analytics/top-products", tags=["analytics"])
def top_products(limit: int = 5, db: Session = Depends(get_db)):
    rows = (
        db.query(
            Product.sku,
            Product.name,
            func.sum(OrderItem.qty).label("units_sold"),
            func.sum(OrderItem.qty * OrderItem.unit_price).label("revenue"),
        )
        .join(OrderItem, OrderItem.product_id == Product.id)
        .group_by(Product.id)
        .order_by(text("revenue DESC"))
        .limit(limit)
        .all()
    )
    return [
        {"sku": r.sku, "name": r.name, "units_sold": int(r.units_sold), "revenue": float(r.revenue)}
        for r in rows
    ]


@app.get("/analytics/stock-alerts", tags=["analytics"])
def stock_alerts(db: Session = Depends(get_db)):
    rows = db.query(Product).filter(Product.stock_qty <= Product.reorder_threshold).all()
    return [
        {"sku": p.sku, "name": p.name, "stock_qty": p.stock_qty, "reorder_threshold": p.reorder_threshold}
        for p in rows
    ]


# ---------------- SSE ----------------
@app.get("/stream/stock-alerts", tags=["realtime"])
async def stream_alerts():
    async def event_generator():
        while True:
            db = SessionLocal()
            try:
                low = db.query(Product).filter(Product.stock_qty <= Product.reorder_threshold).all()
                payload = [{"sku": p.sku, "name": p.name, "stock_qty": p.stock_qty} for p in low]
                yield {"event": "stock_alert", "data": payload}
            finally:
                db.close()
            await asyncio.sleep(5)
    return EventSourceResponse(event_generator())


# ---------------- Upgraded SPA Frontend ----------------
@app.get("/", response_class=HTMLResponse, tags=["system"])
def root():
    return HTML_PAGE


HTML_PAGE = """
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<title>Inventory & Order Management — Operations Console</title>
<meta name="viewport" content="width=device-width, initial-scale=1" />
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=JetBrains+Mono:wght@500;600&display=swap" rel="stylesheet">
<style>
  :root{
    --bg:#0B0E14; --surface:#121722; --surface-2:#182030; --border:#242C3D;
    --text:#E6EAF2; --muted:#8A93A6; --accent:#4C7DFF;
    --green:#2ECC8F; --red:#FF5C6C; --amber:#F4B740;
  }
  *{box-sizing:border-box;margin:0;padding:0}
  body{background:var(--bg);color:var(--text);font-family:'Inter',system-ui,sans-serif;padding:28px;max-width:1440px;margin:0 auto}
  .mono{font-family:'JetBrains Mono',monospace}
  header{display:flex;justify-content:space-between;align-items:flex-end;padding-bottom:18px;border-bottom:1px solid var(--border);margin-bottom:22px}
  .eyebrow{font-size:.72rem;letter-spacing:.08em;text-transform:uppercase;color:var(--muted);font-weight:600}
  h1{font-size:1.45rem;font-weight:700;margin-top:2px;letter-spacing:-.02em}
  .nav-links{display:flex;gap:16px;font-size:.8rem}
  .nav-links a{color:var(--muted);text-decoration:none;padding:6px 10px;border:1px solid var(--border);border-radius:8px;transition:.15s}
  .nav-links a:hover{color:var(--text);border-color:var(--accent)}
  .kpi-grid{display:grid;grid-template-columns:repeat(6,1fr);gap:14px;margin-bottom:22px}
  .kpi{background:var(--surface);border:1px solid var(--border);border-radius:12px;padding:16px 18px}
  .kpi-label{font-size:.7rem;letter-spacing:.06em;text-transform:uppercase;color:var(--muted);font-weight:600}
  .kpi-value{font-family:'JetBrains Mono',monospace;font-size:1.45rem;font-weight:600;margin-top:6px;font-variant-numeric:tabular-nums}
  .kpi.primary{border-left:3px solid var(--accent)}
  .kpi.warn .kpi-value{color:var(--amber)}
  .kpi.good .kpi-value{color:var(--green)}
  .main-grid{display:grid;grid-template-columns:1.6fr 1fr;gap:18px}
  .panel{background:var(--surface);border:1px solid var(--border);border-radius:12px;padding:18px;margin-bottom:18px}
  .panel-header{display:flex;justify-content:space-between;align-items:center;margin-bottom:14px}
  .panel-title{font-size:.78rem;letter-spacing:.06em;text-transform:uppercase;color:var(--muted);font-weight:600}
  table{width:100%;border-collapse:collapse;font-size:.82rem}
  th{text-align:left;color:var(--muted);font-weight:600;font-size:.7rem;text-transform:uppercase;letter-spacing:.04em;padding:8px 10px;border-bottom:1px solid var(--border)}
  td{padding:10px;border-bottom:1px solid var(--border);font-family:'JetBrains Mono',monospace;font-variant-numeric:tabular-nums}
  tr:hover td{background:var(--surface-2)}
  .pill{display:inline-block;padding:2px 8px;border-radius:999px;font-size:.7rem;font-weight:600}
  .pill-pending{background:rgba(244,183,64,.15);color:var(--amber)}
  .pill-shipped{background:rgba(76,125,255,.18);color:#7EA2FF}
  .pill-delivered{background:rgba(46,204,143,.15);color:var(--green)}
  .pill-cancelled{background:rgba(255,92,108,.15);color:var(--red)}
  .btn{background:var(--accent);color:#fff;border:none;border-radius:8px;padding:8px 14px;font-size:.8rem;font-weight:600;cursor:pointer;transition:.15s}
  .btn:hover{filter:brightness(1.1)}
  .btn-ghost{background:transparent;border:1px solid var(--border);color:var(--text)}
  .btn-ghost:hover{border-color:var(--accent)}
  .btn-sm{padding:4px 10px;font-size:.72rem}
  .form-row{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-bottom:12px}
  .field label{display:block;font-size:.7rem;color:var(--muted);margin-bottom:4px;text-transform:uppercase;letter-spacing:.04em}
  .field input, .field select, .field textarea{width:100%;background:var(--surface-2);border:1px solid var(--border);color:var(--text);border-radius:8px;padding:8px 10px;font-size:.82rem;font-family:'Inter',sans-serif}
  .field input:focus, .field select:focus, .field textarea:focus{outline:none;border-color:var(--accent)}
  .alert-stream{max-height:220px;overflow-y:auto}
  .alert-item{background:var(--surface-2);border-left:3px solid var(--amber);padding:8px 12px;border-radius:6px;font-size:.78rem;margin-bottom:6px;font-family:'JetBrains Mono',monospace}
  .stock-bar{height:6px;background:var(--surface-2);border-radius:3px;overflow:hidden;margin-top:4px}
  .stock-bar > div{height:100%;background:var(--green)}
  .stock-bar.low > div{background:var(--red)}
  .flex{display:flex;align-items:center;gap:8px}
  .dot{width:6px;height:6px;border-radius:50%;display:inline-block}
  .dot-green{background:var(--green)}
  .dot-amber{background:var(--amber)}
  .toast{position:fixed;bottom:24px;right:24px;background:var(--surface-2);border:1px solid var(--border);border-left:3px solid var(--green);padding:12px 16px;border-radius:10px;font-size:.82rem;max-width:340px;opacity:0;transform:translateY(10px);transition:.25s;z-index:1000}
  .toast.show{opacity:1;transform:translateY(0)}
  .toast.error{border-left-color:var(--red)}
  @media(max-width:1100px){.kpi-grid{grid-template-columns:repeat(3,1fr)}.main-grid{grid-template-columns:1fr}}
</style>
</head>
<body>
  <header>
    <div>
      <div class="eyebrow">Commercial Operations</div>
      <h1>Inventory &amp; Order Management API</h1>
    </div>
    <div class="nav-links">
      <a href="/docs" target="_blank">Swagger UI</a>
      <a href="/redoc" target="_blank">ReDoc</a>
      <a href="/health" target="_blank">Health</a>
      <a href="/stream/stock-alerts" target="_blank">SSE Stream</a>
    </div>
  </header>

  <div class="kpi-grid">
    <div class="kpi primary"><div class="kpi-label">Total Revenue</div><div class="kpi-value" id="kpi-revenue">—</div></div>
    <div class="kpi good"><div class="kpi-label">Total Profit</div><div class="kpi-value" id="kpi-profit">—</div></div>
    <div class="kpi"><div class="kpi-label">Products</div><div class="kpi-value" id="kpi-products">—</div></div>
    <div class="kpi"><div class="kpi-label">Orders</div><div class="kpi-value" id="kpi-orders">—</div></div>
    <div class="kpi"><div class="kpi-label">Warehouses</div><div class="kpi-value" id="kpi-warehouses">—</div></div>
    <div class="kpi warn"><div class="kpi-label">Low Stock Alerts</div><div class="kpi-value" id="kpi-lowstock">—</div></div>
  </div>

  <div class="main-grid">
    <div>
      <div class="panel">
        <div class="panel-header">
          <div class="panel-title">Product Inventory</div>
          <button class="btn btn-ghost btn-sm" onclick="loadAll()">↻ Refresh</button>
        </div>
        <table>
          <thead><tr><th>SKU</th><th>Product</th><th>Category</th><th>Cost</th><th>Price</th><th>Stock</th><th>Status</th></tr></thead>
          <tbody id="product-rows"></tbody>
        </table>
      </div>

      <div class="panel">
        <div class="panel-header">
          <div class="panel-title">Recent Orders</div>
          <div class="eyebrow">State machine: pending → shipped → delivered</div>
        </div>
        <table>
          <thead><tr><th>ID</th><th>Customer</th><th>Items</th><th>Status</th><th>Created</th><th>Actions</th></tr></thead>
          <tbody id="order-rows"></tbody>
        </table>
      </div>
    </div>

    <div>
      <div class="panel">
        <div class="panel-header"><div class="panel-title">Create Order</div></div>
        <div class="form-row">
          <div class="field"><label>Customer ID</label><input id="order-customer" placeholder="CUST-100" value="CUST-100"></div>
          <div class="field"><label>Product</label><select id="order-product"></select></div>
        </div>
        <div class="form-row">
          <div class="field"><label>Quantity</label><input id="order-qty" type="number" min="1" value="1"></div>
          <div class="field"><label>API Key</label><input id="api-key" type="password" value="my-secret-key-123"></div>
        </div>
        <button class="btn" style="width:100%" onclick="submitOrder()">Create Order (Atomic Stock Decrement)</button>
        <div id="order-result" style="margin-top:10px;font-size:.78rem;color:var(--muted)"></div>
      </div>

      <div class="panel">
        <div class="panel-header"><div class="panel-title">Live Stock Alerts (SSE)</div><span class="flex"><span class="dot dot-green" id="sse-dot"></span><span style="font-size:.7rem;color:var(--muted)" id="sse-status">connecting…</span></span></div>
        <div class="alert-stream" id="alert-stream"><div style="font-size:.78rem;color:var(--muted)">Waiting for alerts…</div></div>
      </div>

      <div class="panel">
        <div class="panel-header"><div class="panel-title">Top Products by Revenue</div></div>
        <table>
          <thead><tr><th>SKU</th><th>Product</th><th>Units</th><th>Revenue</th></tr></thead>
          <tbody id="top-rows"></tbody>
        </table>
      </div>
    </div>
  </div>

  <div class="toast" id="toast"></div>

<script>
const API = '';
const fmt = n => '₹ ' + Number(n).toLocaleString('en-IN', {maximumFractionDigits: 0});
let productCache = [];

function toast(msg, isErr=false){
  const t = document.getElementById('toast');
  t.textContent = msg;
  t.classList.toggle('error', isErr);
  t.classList.add('show');
  setTimeout(()=>t.classList.remove('show'), 2800);
}

async function api(path, opts={}){
  const res = await fetch(API + path, opts);
  if(!res.ok){
    const txt = await res.text();
    throw new Error(txt || ('HTTP ' + res.status));
  }
  return res.json();
}

async function loadSummary(){
  try{
    const s = await api('/api/summary');
    document.getElementById('kpi-revenue').textContent = fmt(s.total_revenue);
    document.getElementById('kpi-profit').textContent = fmt(s.total_profit);
    document.getElementById('kpi-products').textContent = s.total_products;
    document.getElementById('kpi-orders').textContent = s.total_orders;
    document.getElementById('kpi-warehouses').textContent = s.total_warehouses;
    document.getElementById('kpi-lowstock').textContent = s.low_stock_count;
  }catch(e){ console.error(e); }
}

async function loadProducts(){
  try{
    const prods = await api('/products');
    productCache = prods;
    const rows = document.getElementById('product-rows');
    rows.innerHTML = '';
    const sel = document.getElementById('order-product');
    sel.innerHTML = '';
    prods.forEach(p=>{
      const low = p.stock_qty <= p.reorder_threshold;
      const pct = Math.min(100, (p.stock_qty / Math.max(1, p.reorder_threshold * 3)) * 100);
      rows.innerHTML += `<tr>
        <td>${p.sku}</td>
        <td style="font-family:Inter">${p.name}</td>
        <td style="font-family:Inter">${p.category}</td>
        <td>${fmt(p.cost)}</td>
        <td>${fmt(p.price)}</td>
        <td>${p.stock_qty}<div class="stock-bar ${low?'low':''}"><div style="width:${pct}%"></div></div></td>
        <td>${low ? '<span class="pill pill-cancelled">LOW</span>' : '<span class="pill pill-delivered">OK</span>'}</td>
      </tr>`;
      sel.innerHTML += `<option value="${p.id}">${p.name} (${p.sku}) — ₹${p.price}</option>`;
    });
  }catch(e){ console.error(e); }
}

async function loadOrders(){
  try{
    const orders = await api('/api/orders');
    const rows = document.getElementById('order-rows');
    rows.innerHTML = '';
    orders.forEach(o=>{
      const items = o.items.map(i=>`${i.qty}×#${i.product_id}`).join(', ');
      const canShip = o.status === 'pending';
      const canDeliver = o.status === 'shipped';
      const actions = `
        ${canShip ? `<button class="btn btn-sm btn-ghost" onclick="updateStatus(${o.id},'shipped')">Ship</button>` : ''}
        ${canDeliver ? `<button class="btn btn-sm btn-ghost" onclick="updateStatus(${o.id},'delivered')">Deliver</button>` : ''}
        ${o.status === 'pending' ? `<button class="btn btn-sm btn-ghost" onclick="updateStatus(${o.id},'cancelled')">Cancel</button>` : ''}
      `;
      rows.innerHTML += `<tr>
        <td>#${o.id}</td>
        <td style="font-family:Inter">${o.customer_id}</td>
        <td>${items}</td>
        <td><span class="pill pill-${o.status}">${o.status}</span></td>
        <td style="font-size:.72rem;color:var(--muted)">${o.created_at.slice(0,19).replace('T',' ')}</td>
        <td>${actions}</td>
      </tr>`;
    });
  }catch(e){ console.error(e); }
}

async function loadTop(){
  try{
    const top = await api('/analytics/top-products');
    const rows = document.getElementById('top-rows');
    rows.innerHTML = '';
    top.forEach(t=>{
      rows.innerHTML += `<tr>
        <td>${t.sku}</td>
        <td style="font-family:Inter">${t.name}</td>
        <td>${t.units_sold}</td>
        <td>${fmt(t.revenue)}</td>
      </tr>`;
    });
  }catch(e){ console.error(e); }
}

async function loadAll(){
  await Promise.all([loadSummary(), loadProducts(), loadOrders(), loadTop()]);
}

async function submitOrder(){
  const customer_id = document.getElementById('order-customer').value.trim();
  const product_id = parseInt(document.getElementById('order-product').value);
  const qty = parseInt(document.getElementById('order-qty').value);
  const key = document.getElementById('api-key').value;
  const resultEl = document.getElementById('order-result');

  if(!customer_id || !product_id || !qty){ toast('Fill all order fields', true); return; }
  resultEl.textContent = 'Submitting order…';

  try{
    const res = await api('/orders', {
      method:'POST',
      headers:{'Content-Type':'application/json','x-api-key':key},
      body: JSON.stringify({customer_id, items:[{product_id, qty}]})
    });
    resultEl.textContent = `Order #${res.id} created. Stock decremented atomically.`;
    toast(`Order #${res.id} created (stock decremented)`);
    await loadAll();
  }catch(e){
    resultEl.textContent = 'Error: ' + e.message;
    toast('Order failed: ' + e.message, true);
  }
}

async function updateStatus(orderId, status){
  const key = document.getElementById('api-key').value;
  try{
    await api(`/orders/${orderId}/status`, {
      method:'PATCH',
      headers:{'Content-Type':'application/json','x-api-key':key},
      body: JSON.stringify({status})
    });
    toast(`Order #${orderId} → ${status}`);
    await loadOrders();
    await loadSummary();
  }catch(e){
    toast('Transition failed: ' + e.message, true);
  }
}

function initSSE(){
  const es = new EventSource('/stream/stock-alerts');
  const stream = document.getElementById('alert-stream');
  const dot = document.getElementById('sse-dot');
  const status = document.getElementById('sse-status');
  es.onopen = ()=>{ status.textContent = 'live'; dot.className = 'dot dot-green'; };
  es.addEventListener('stock_alert', ev=>{
    try{
      const data = JSON.parse(ev.data);
      if(data.length === 0){
        stream.innerHTML = '<div style="font-size:.78rem;color:var(--muted)">No low-stock items.</div>';
        return;
      }
      stream.innerHTML = data.map(d=>`<div class="alert-item">⚠ ${d.sku} — ${d.name}: only ${d.stock_qty} left</div>`).join('');
    }catch(err){ console.error(err); }
  });
  es.onerror = ()=>{ status.textContent = 'reconnecting…'; dot.className = 'dot dot-amber'; };
}

// Auto-refresh data every 8s
setInterval(()=>{ loadSummary(); loadProducts(); loadOrders(); }, 8000);

loadAll();
initSSE();
</script>
</body>
</html>
"""
