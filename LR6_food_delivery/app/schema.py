from __future__ import annotations

import logging
import os
from collections.abc import AsyncGenerator
from dataclasses import replace
from datetime import datetime
from decimal import Decimal

import strawberry
from graphql import GraphQLError
from strawberry.dataloader import DataLoader
from strawberry.types import Info

from app import db, events, services


log = logging.getLogger(__name__)
OrderStatus = strawberry.enum(db.OrderStatus)
FINAL_STATES = {OrderStatus.CANCELLED, OrderStatus.DELIVERED}
ERROR_CODES = {
    services.NotFound: "NOT_FOUND",
    services.TransitionNotAllowed: "TRANSITION_NOT_ALLOWED",
    services.OrderValidationError: "VALIDATION_ERROR",
}


async def checked(operation):
    try:
        return await operation
    except tuple(ERROR_CODES) as exc:
        raise GraphQLError(str(exc), extensions={"code": ERROR_CODES[type(exc)]}) from exc
    except Exception as exc:
        log.exception("Ошибка при выполнении операции GraphQL")
        raise GraphQLError("Internal error", extensions={"code": "INTERNAL_ERROR"}) from exc


def integer_id(value):
    try:
        number = int(value)
    except ValueError:
        return 0
    return number if 0 < number <= 2_147_483_647 else 0


def loader(read, default=None):
    async def load(keys):
        found = await read(keys)
        return [found.get(key, default) for key in keys]
    return DataLoader(load_fn=load)


async def get_context():
    if os.getenv("USE_DATALOADER", "1") != "1":
        return {}
    return {
        "restaurants": loader(db.get_restaurants),
        "dishes": loader(db.get_dishes),
        "items": loader(db.get_items_by_orders, ()),
    }


async def related(info, name, key, read):
    batch = info.context.get(name)
    return await checked(batch.load(key) if batch is not None else read(key))


@strawberry.type
class Restaurant:
    id: strawberry.ID
    name: str
    address: str

    @strawberry.field
    async def dishes(self) -> list[Dish]:
        return [to_dish(row) for row in await checked(db.list_dishes(int(self.id)))]


@strawberry.type
class Dish:
    id: strawberry.ID
    name: str
    price: Decimal
    restaurant_id: strawberry.Private[int]

    @strawberry.field
    async def restaurant(self, info: Info) -> Restaurant:
        row = await related(info, "restaurants", self.restaurant_id, db.get_restaurant)
        return to_restaurant(row)


@strawberry.type
class OrderItem:
    quantity: int
    price: Decimal
    dish_id: strawberry.Private[int]

    @strawberry.field
    def amount(self) -> Decimal:
        return self.price * self.quantity

    @strawberry.field
    async def dish(self, info: Info) -> Dish:
        return to_dish(await related(info, "dishes", self.dish_id, db.get_dish))


@strawberry.type
class Order:
    id: strawberry.ID
    status: OrderStatus
    total: Decimal
    created_at: datetime
    customer_name: str
    delivery_address: str
    cancel_reason: str | None
    restaurant_id: strawberry.Private[int]

    @strawberry.field
    async def restaurant(self, info: Info) -> Restaurant:
        row = await related(info, "restaurants", self.restaurant_id, db.get_restaurant)
        return to_restaurant(row)

    @strawberry.field
    async def items(self, info: Info) -> list[OrderItem]:
        rows = await related(info, "items", int(self.id), db.get_items)
        return [OrderItem(dish_id=row.dish_id, price=row.price, quantity=row.quantity)
                for row in rows]


def to_restaurant(row):
    return Restaurant(id=strawberry.ID(str(row.id)), name=row.name, address=row.address)


def to_dish(row):
    return Dish(id=strawberry.ID(str(row.id)), name=row.name, price=row.price,
                restaurant_id=row.restaurant_id)


def to_order(row):
    return Order(
        id=strawberry.ID(str(row.id)), status=row.status, total=row.total,
        created_at=row.created_at, customer_name=row.customer_name,
        delivery_address=row.delivery_address, cancel_reason=row.cancel_reason,
        restaurant_id=row.restaurant_id,
    )


@strawberry.input
class CreateOrderItemInput:
    dish_id: strawberry.ID
    quantity: int


@strawberry.input
class CreateOrderInput:
    restaurant_id: strawberry.ID
    customer_name: str
    delivery_address: str
    items: list[CreateOrderItemInput]


@strawberry.type
class Query:
    @strawberry.field
    async def order(self, id: strawberry.ID) -> Order | None:
        row = await checked(db.get_order(integer_id(id)))
        return to_order(row) if row is not None else None

    @strawberry.field
    async def orders(self, status: OrderStatus | None = None) -> list[Order]:
        return [to_order(row) for row in await checked(db.list_orders(status))]

    @strawberry.field
    async def restaurants(self) -> list[Restaurant]:
        return [to_restaurant(row) for row in await checked(db.list_restaurants())]


@strawberry.type
class Mutation:
    @strawberry.mutation
    async def create_order(self, input: CreateOrderInput) -> Order | None:
        items = [services.Item(integer_id(item.dish_id), item.quantity) for item in input.items]
        return to_order(await checked(services.create_order(
            integer_id(input.restaurant_id), input.customer_name, input.delivery_address, items
        )))

    @strawberry.mutation
    async def accept_order(self, id: strawberry.ID) -> Order | None:
        return to_order(await checked(services.accept(integer_id(id))))

    @strawberry.mutation
    async def mark_order_ready(self, id: strawberry.ID) -> Order | None:
        return to_order(await checked(services.mark_ready(integer_id(id))))

    @strawberry.mutation
    async def mark_order_delivered(self, id: strawberry.ID) -> Order | None:
        return to_order(await checked(services.mark_delivered(integer_id(id))))

    @strawberry.mutation
    async def cancel_order(self, id: strawberry.ID, reason: str) -> Order | None:
        return to_order(await checked(services.cancel(integer_id(id), reason)))


@strawberry.type
class Subscription:
    @strawberry.subscription
    async def order_status_changed(self, order_id: strawberry.ID) -> AsyncGenerator[Order | None, None]:
        id = integer_id(order_id)
        async with events.status_lock:
            row = await checked(db.get_order(id))
            if row is None:
                raise GraphQLError(f"Заказ {id} не найден", extensions={"code": "NOT_FOUND"})
            current = to_order(row)
            queue = events.subscribe(id) if current.status not in FINAL_STATES else None
        try:
            yield current
            if queue is not None:
                while current.status not in FINAL_STATES:
                    event = await queue.get()
                    current = replace(current, status=event.status, cancel_reason=event.cancel_reason)
                    yield current
        finally:
            if queue is not None:
                events.unsubscribe(id, queue)


schema = strawberry.Schema(query=Query, mutation=Mutation, subscription=Subscription)
