import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import select

from app import db


MENUS = {
    "Тёплый угол": ["Сырники", "Блины", "Каша", "Суп", "Запеканка"],
    "Открытая печь": ["Маргарита", "Фокачча", "Кальцоне", "Лазанья", "Ризотто"],
    "Зелёный сад": ["Хумус", "Фалафель", "Табуле", "Салат", "Рататуй"],
    "Рис и пар": ["Удон", "Рамен", "Гёдза", "Онигири", "Тяхан"],
    "Сибирский обед": ["Пельмени", "Щи", "Вареники", "Гречка", "Котлета"],
}


async def seed():
    await db.create_tables()
    async with db.engine.begin() as conn:
        if await conn.scalar(select(db.restaurants.c.id).limit(1)) is not None:
            print("Учебные данные уже загружены")
            return
        statuses = list(db.OrderStatus)
        start = datetime(2026, 12, 1, 5, 0, tzinfo=timezone.utc)
        for r, (name, menu) in enumerate(MENUS.items(), 1):
            restaurant_id = await conn.scalar(db.restaurants.insert().values(
                name=name, address=f"Новосибирск, ул. Учебная, {r}"
            ).returning(db.restaurants.c.id))
            dishes = []
            for j in range(10):
                price = Decimal(160 + 30 * j + 10 * r) + Decimal("0.50")
                dish_id = await conn.scalar(db.dishes.insert().values(
                    restaurant_id=restaurant_id, name=f"{menu[j // 2]} №{j % 2 + 1}", price=price,
                ).returning(db.dishes.c.id))
                dishes.append((dish_id, price))
            for i in range(20):
                status = statuses[i % len(statuses)]
                entries = [(dishes[i % 10], 1 + i % 3), (dishes[(i + 1) % 10], 1)]
                total = sum(price * quantity for (_, price), quantity in entries)
                order_id = await conn.scalar(db.orders.insert().values(
                    restaurant_id=restaurant_id, customer_name=f"Клиент {20 * (r - 1) + i + 1}",
                    delivery_address=f"Новосибирск, ул. Заказная, {i + 1}",
                    status=status, total=total,
                    cancel_reason="Клиент изменил планы" if status == db.OrderStatus.CANCELLED else None,
                    created_at=start + timedelta(minutes=20 * (r - 1) + i),
                ).returning(db.orders.c.id))
                await conn.execute(db.order_items.insert(), [
                    dict(order_id=order_id, dish_id=dish_id, price=price, quantity=quantity)
                    for (dish_id, price), quantity in entries
                ])
    print("Загружено 5 ресторанов, 50 блюд и 100 заказов")


async def main():
    try:
        await seed()
    finally:
        await db.engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
