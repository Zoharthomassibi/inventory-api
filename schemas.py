from pydantic import BaseModel, Field
from typing import List, Optional
from datetime import datetime


class ProductCreate(BaseModel):
    sku: str = Field(..., min_length=2, max_length=64)
    name: str = Field(..., min_length=2, max_length=200)
    category: str
    cost: float = Field(..., ge=0)
    price: float = Field(..., ge=0)
    stock_qty: int = Field(0, ge=0)
    reorder_threshold: int = Field(10, ge=0)


class ProductOut(ProductCreate):
    id: int

    class Config:
        from_attributes = True


class OrderItemIn(BaseModel):
    product_id: int
    qty: int = Field(..., gt=0)


class OrderCreate(BaseModel):
    customer_id: str
    items: List[OrderItemIn]


class OrderItemOut(BaseModel):
    product_id: int
    qty: int
    unit_price: float

    class Config:
        from_attributes = True


class OrderOut(BaseModel):
    id: int
    customer_id: str
    status: str
    created_at: datetime
    items: List[OrderItemOut]

    class Config:
        from_attributes = True


class StatusUpdate(BaseModel):
    status: str
