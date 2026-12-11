import os
from enum import Enum

from sqlalchemy import (
    CheckConstraint, Column, DateTime, Enum as SqlEnum, ForeignKey,
    Integer, MetaData, Numeric, Table, Text, func, select,
)
from sqlalchemy.ext.asyncio import create_async_engine


class OrderStatus(str, Enum):
    CREATED = "CREATED"
    ACCEPTED = "ACCEPTED"
    READY = "READY"
    DELIVERED = "DELIVERED"
    CANCELLED = "CANCELLED"


metadata = MetaData()
restaurants = Table(
    "restaurants", metadata,
    Column("id", Integer, primary_key=True),
    Column("name", Text, nullable=False),
    Column("address", Text, nullable=False),
)
dishes = Table(
    "dishes", metadata,
    Column("id", Integer, primary_key=True),
    Column("restaurant_id", ForeignKey("restaurants.id"), nullable=False, index=True),
    Column("name", Text, nullable=False),
    Column("price", Numeric(10, 2), nullable=False),
    CheckConstraint("price >= 0"),
)
orders = Table(
    "orders", metadata,
    Column("id", Integer, primary_key=True),
    Column("restaurant_id", ForeignKey("restaurants.id"), nullable=False),
    Column("customer_name", Text, nullable=False),
    Column("delivery_address", Text, nullable=False),
    Column("status", SqlEnum(OrderStatus, name="order_status"), nullable=False, index=True),
    Column("cancel_reason", Text),
    Column("total", Numeric(10, 2), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
)
order_items = Table(
    "order_items", metadata,
    Column("order_id", ForeignKey("orders.id"), primary_key=True),
    Column("dish_id", ForeignKey("dishes.id"), primary_key=True),
    Column("quantity", Integer, nullable=False),
    Column("price", Numeric(10, 2), nullable=False),
    CheckConstraint("quantity BETWEEN 1 AND 20"),
)
engine = create_async_engine(os.environ["DATABASE_URL"], echo=True)


async def create_tables():
    async with engine.begin() as conn:
        await conn.run_sync(metadata.create_all)


async def _one(statement):
    async with engine.connect() as conn:
        return (await conn.execute(statement)).mappings().one_or_none()


async def _all(statement):
    async with engine.connect() as conn:
        return (await conn.execute(statement)).mappings().all()


async def get_restaurant(id):
    return await _one(select(restaurants).where(restaurants.c.id == id))


async def get_dish(id):
    return await _one(select(dishes).where(dishes.c.id == id))


async def get_order(id):
    return await _one(select(orders).where(orders.c.id == id))


async def get_items(order_id):
    return await _all(
        select(order_items).where(order_items.c.order_id == order_id)
        .order_by(order_items.c.dish_id)
    )


async def list_dishes(restaurant_id):
    return await _all(
        select(dishes).where(dishes.c.restaurant_id == restaurant_id).order_by(dishes.c.id)
    )


async def list_restaurants():
    return await _all(select(restaurants).order_by(restaurants.c.id))


async def list_orders(status=None):
    statement = select(orders).order_by(orders.c.created_at.desc(), orders.c.id.desc())
    if status is not None:
        statement = statement.where(orders.c.status == status)
    return await _all(statement)


async def get_restaurants(ids):
    rows = await _all(select(restaurants).where(restaurants.c.id.in_(ids)))
    return {row.id: row for row in rows}


async def get_dishes(ids):
    rows = await _all(select(dishes).where(dishes.c.id.in_(ids)))
    return {row.id: row for row in rows}


async def get_items_by_orders(order_ids):
    rows = await _all(
        select(order_items).where(order_items.c.order_id.in_(order_ids))
        .order_by(order_items.c.order_id, order_items.c.dish_id)
    )
    grouped = {id: [] for id in order_ids}
    for row in rows:
        grouped[row.order_id].append(row)
    return grouped
