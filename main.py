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

# Create tables on startup (safe if they already exist)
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


# ---------------- Health ----------------
@app.get("/health", tags=["system"])
def health():
    return {"status": "ok", "timestamp": datetime.utcnow().isoformat()}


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
    db.flush()  # get order.id before committing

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
    rows = (
        db.query(Product)
        .filter(Product.stock_qty <= Product.reorder_threshold)
        .all()
    )
    return [
        {
            "sku": p.sku,
            "name": p.name,
            "stock_qty": p.stock_qty,
            "reorder_threshold": p.reorder_threshold,
        }
        for p in rows
    ]


# ---------------- SSE Stock Alerts ----------------
@app.get("/stream/stock-alerts", tags=["realtime"])
async def stream_alerts():
    async def event_generator():
        while True:
            db = SessionLocal()
            try:
                low = (
                    db.query(Product)
                    .filter(Product.stock_qty <= Product.reorder_threshold)
                    .all()
                )
                payload = [
                    {"sku": p.sku, "name": p.name, "stock_qty": p.stock_qty}
                    for p in low
                ]
                yield {"event": "stock_alert", "data": payload}
            finally:
                db.close()
            await asyncio.sleep(5)

    return EventSourceResponse(event_generator())


# ---------------- Minimal frontend ----------------
@app.get("/", response_class=HTMLResponse, tags=["system"])
def root():
    return """
    <html>
      <head><title>Inventory API</title>
      <style>
        body{font-family:system-ui;background:#0E1117;color:#E6EAF2;padding:40px;max-width:720px;margin:auto}
        h1{font-size:1.4rem} code{background:#1B2029;padding:2px 6px;border-radius:4px}
        a{color:#4C7DFF}
      </style></head>
      <body>
        <h1>Inventory & Order Management API</h1>
        <p>Explore the interactive API documentation:</p>
        <p>→ <a href="/docs">/docs</a> (Swagger UI)</p>
        <p>→ <a href="/redoc">/redoc</a> (ReDoc)</p>
        <p>→ <a href="/health">/health</a></p>
        <p>→ <a href="/products">/products</a></p>
        <p>→ <a href="/analytics/stock-alerts">/analytics/stock-alerts</a></p>
        <p>→ <a href="/stream/stock-alerts">/stream/stock-alerts</a> (SSE)</p>
      </body>
    </html>
    """
