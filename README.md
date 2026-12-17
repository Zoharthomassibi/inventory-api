# Inventory & Order Management API

🔗 **Live Console:** https://inventory-api-l0v8.onrender.com/  
📘 **Swagger UI:** https://inventory-api-l0v8.onrender.com/docs  
❤️ **Health:** https://inventory-api-l0v8.onrender.com/health

> Free tier note: first request after inactivity may take ~50 seconds to wake.

## Architecture

- **FastAPI** — async REST API with OpenAPI docs
- **PostgreSQL** — 5-table normalized schema with foreign keys
- **SQLAlchemy** — ORM with row-level locking (`with_for_update`)
- **SSE** — real-time stock alerts stream
- **pytest** — 10+ tests including rollback validation
- **Docker Compose** — API + Postgres
- **GitHub Actions** — CI on every push

## Schema

- `products` (sku, name, category, cost, price, stock_qty, reorder_threshold)
- `warehouses` (id, city, capacity)
- `orders` (id, customer_id, status, created_at)
- `order_items` (order_id, product_id, qty, unit_price)
- `stock_movements` (product_id, warehouse_id, delta, reason, timestamp)

## Endpoints

| Method | Path | Description |
|---|---|---|
| GET | `/health` | Service health |
| POST | `/products` | Create product |
| GET | `/products?low_stock=true` | List products / filter low stock |
| POST | `/orders` | Create order (atomic stock decrement) |
| PATCH | `/orders/{id}/status` | State machine transition |
| GET | `/analytics/top-products` | Top products by revenue |
| GET | `/analytics/stock-alerts` | Products below reorder threshold |
| GET | `/stream/stock-alerts` | SSE real-time stock alerts |
| GET | `/docs` | Swagger UI |
| GET | `/redoc` | ReDoc |

## Order lifecycle

`pending → shipped → delivered` (or `pending → cancelled`)

Invalid transitions return `400`.

## Local development

```bash
docker-compose up --build
```

### Screenshots

![Operations Console]<img width="1855" height="892" alt="image" src="https://github.com/user-attachments/assets/4971c97e-8d5a-4550-ab13-3ec40e9d1913" />
