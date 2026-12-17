from database import SessionLocal, engine
from models import Base, Product, Warehouse

Base.metadata.create_all(bind=engine)

db = SessionLocal()

if db.query(Product).count() == 0:
    products = [
        Product(sku="APL-IP15-128", name="iPhone 15", category="Smartphones", cost=70000, price=79500, stock_qty=40, reorder_threshold=10),
        Product(sku="SNY-WH1000-5", name="Sony WH-1000XM5", category="Audio", cost=22800, price=29900, stock_qty=25, reorder_threshold=8),
        Product(sku="SAM-GS24-256", name="Samsung Galaxy S24", category="Smartphones", cost=64500, price=74900, stock_qty=30, reorder_threshold=10),
        Product(sku="DL-XPS13-512", name="Dell XPS 13", category="Laptops", cost=122500, price=149000, stock_qty=12, reorder_threshold=5),
        Product(sku="APL-MBA-M3", name="MacBook Air M3", category="Laptops", cost=108000, price=134900, stock_qty=15, reorder_threshold=5),
        Product(sku="APL-APP2", name="AirPods Pro 2", category="Audio", cost=17700, price=24900, stock_qty=60, reorder_threshold=15),
        Product(sku="OP-12-256", name="OnePlus 12", category="Smartphones", cost=52400, price=64999, stock_qty=35, reorder_threshold=10),
        Product(sku="GGL-PX8-128", name="Google Pixel 8", category="Smartphones", cost=56800, price=69999, stock_qty=22, reorder_threshold=8),
    ]
    db.add_all(products)

if db.query(Warehouse).count() == 0:
    db.add_all([
        Warehouse(city="Mumbai", capacity=500),
        Warehouse(city="Bengaluru", capacity=400),
        Warehouse(city="Delhi", capacity=600),
        Warehouse(city="Chennai", capacity=300),
    ])

db.commit()
db.close()
print("Seed complete.")
