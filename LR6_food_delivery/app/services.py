from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import select

from app import db, events
from app.db import OrderStatus


class NotFound(Exception):
    pass


class TransitionNotAllowed(Exception):
    pass


class OrderValidationError(Exception):
    pass


@dataclass(frozen=True)
class Item:
    dish_id: int
    quantity: int


async def create_order(restaurant_id, customer_name, delivery_address, items):
    if not 1 <= len(items) <= 10:
        raise OrderValidationError("В заказе должно быть от 1 до 10 позиций")
    dish_ids = {item.dish_id for item in items}
    if len(dish_ids) != len(items):
        raise OrderValidationError("Блюдо может встречаться в заказе только один раз")
    if any(not 1 <= item.quantity <= 20 for item in items):
        raise OrderValidationError("Количество порций должно быть от 1 до 20")
    customer_name = customer_name.strip()
    delivery_address = delivery_address.strip()
    if not customer_name or not delivery_address:
        raise OrderValidationError("Укажите имя клиента и адрес доставки")

    async with db.engine.begin() as conn:
        restaurant = await conn.scalar(
            select(db.restaurants.c.id).where(db.restaurants.c.id == restaurant_id)
        )
        if restaurant is None:
            raise NotFound(f"Ресторан {restaurant_id} не найден")
        rows = (await conn.execute(
            select(db.dishes).where(db.dishes.c.id.in_(dish_ids))
        )).mappings()
        dishes = {row.id: row for row in rows}
        total = Decimal("0.00")
        positions = []
        for item in items:
            dish = dishes.get(item.dish_id)
            if dish is None:
                raise NotFound(f"Блюдо {item.dish_id} не найдено")
            if dish.restaurant_id != restaurant_id:
                raise OrderValidationError("Все блюда должны быть из выбранного ресторана")
            total += dish.price * item.quantity
            positions.append(dict(dish_id=dish.id, price=dish.price, quantity=item.quantity))
        if total > Decimal("99999999.99"):
            raise OrderValidationError("Сумма заказа превышает допустимую")
        result = await conn.execute(db.orders.insert().values(
            restaurant_id=restaurant_id, customer_name=customer_name,
            delivery_address=delivery_address, status=OrderStatus.CREATED, total=total,
        ).returning(db.orders))
        order = result.mappings().one()
        await conn.execute(db.order_items.insert(), [
            dict(position, order_id=order.id) for position in positions
        ])
    return order


async def _change(id, event, allowed, status, reason=None):
    async with events.status_lock:
        async with db.engine.begin() as conn:
            current = (await conn.execute(
                select(db.orders).where(db.orders.c.id == id).with_for_update()
            )).mappings().one_or_none()
            if current is None:
                raise NotFound(f"Заказ {id} не найден")
            if current.status not in allowed:
                raise TransitionNotAllowed(
                    f"Событие {event} недопустимо в состоянии {current.status.value}"
                )
            result = await conn.execute(
                db.orders.update().where(db.orders.c.id == id)
                .values(status=status, cancel_reason=reason).returning(db.orders)
            )
            order = result.mappings().one()
        events.publish(events.OrderStatusChanged(id, status, reason))
    return order


async def accept(id):
    return await _change(id, "accept", (OrderStatus.CREATED,), OrderStatus.ACCEPTED)


async def mark_ready(id):
    return await _change(id, "mark_ready", (OrderStatus.ACCEPTED,), OrderStatus.READY)


async def mark_delivered(id):
    return await _change(id, "mark_delivered", (OrderStatus.READY,), OrderStatus.DELIVERED)


async def cancel(id, reason):
    reason = reason.strip()
    if not 3 <= len(reason) <= 200:
        raise OrderValidationError("Причина отмены должна содержать от 3 до 200 символов")
    return await _change(
        id, "cancel", (OrderStatus.CREATED, OrderStatus.ACCEPTED), OrderStatus.CANCELLED, reason
    )
