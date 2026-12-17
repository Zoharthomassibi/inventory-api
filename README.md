# Inventory & Order Management API

FastAPI service with PostgreSQL for managing inventory, orders, and stock analytics. Built with transactional safety, containerized, and tested.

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

<img width="1840" height="901" alt="image" src="https://github.com/user-attachments/assets/2bd9e4a4-0b4a-44b9-a3bb-dedbaef52f78" />
<img width="1776" height="216" alt="image" src="https://github.com/user-attachments/assets/12c20ac1-a776-443c-b2d2-9571c0cdfad7" />

SWAGGER UI
<img width="1865" height="800" alt="image" src="https://github.com/user-attachments/assets/338c3f16-6829-459f-850e-3c8642d58658" />
<img width="1873" height="577" alt="image" src="https://github.com/user-attachments/assets/ce01c0dc-43ec-4121-a08e-2ae3f3c6133a" />


