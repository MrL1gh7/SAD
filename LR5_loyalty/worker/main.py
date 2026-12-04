import asyncio
import json
import logging
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from common import broker, db
from worker.domain import calculate

log = logging.getLogger(__name__)
READY = Path("worker.ready")


async def process(engine, data):
    operation_id = data["operation_id"]
    kind = data["type"]
    customer_id = data["customer_id"]
    check = data["check_number"]
    amount = Decimal(data["amount"]) if "amount" in data else None

    async with engine.begin() as conn:
        old = (await conn.execute(select(db.operations).where(
            db.operations.c.operation_id == operation_id
        ))).mappings().one_or_none()
        if old is not None:
            # При повторной доставке публикуем сохранённое событие без перерасчёта.
            return db.event_from(old)

        await conn.execute(insert(db.accounts).values(
            customer_id=customer_id, balance=0
        ).on_conflict_do_nothing())
        balance = await conn.scalar(select(db.accounts.c.balance).where(
            db.accounts.c.customer_id == customer_id
        ))
        balance = int(balance)
        purchase = None
        returned = False
        if kind in ("purchase", "return"):
            accepted_check = select(db.operations).where(
                db.operations.c.check_number == check,
                db.operations.c.status == "applied",
            )
            purchase = (await conn.execute(accepted_check.where(
                db.operations.c.type == "purchase"
            ))).mappings().one_or_none()
            if kind == "return" and purchase is not None:
                returned = await conn.scalar(select(accepted_check.where(
                    db.operations.c.type == "return"
                ).exists()))

        delta, reason = calculate(
            kind, balance, amount, data.get("points"), purchase, returned, customer_id
        )
        row = {
            "operation_id": operation_id,
            "type": kind,
            "customer_id": customer_id,
            "store_id": data["store_id"],
            "check_number": check,
            "amount": amount,
            "points_delta": delta,
            "balance_after": balance + delta,
            "status": "rejected" if reason else "applied",
            "reject_reason": reason,
            "occurred_at": datetime.fromisoformat(data["occurred_at"]),
            "processed_at": datetime.now(timezone.utc),
        }
        await conn.execute(db.operations.insert().values(**row))
        if delta:
            await conn.execute(db.accounts.update().where(
                db.accounts.c.customer_id == customer_id
            ).values(balance=row["balance_after"]))
        return db.event_from(row)


async def main():
    READY.unlink(missing_ok=True)
    engine = db.make_engine()
    try:
        async with engine.begin() as conn:
            await db.prepare_schema(conn)
        connection = await broker.connect()
        async with connection:
            channel = await connection.channel(
                publisher_confirms=True, on_return_raises=True
            )
            await channel.set_qos(prefetch_count=1)
            _, queue = await broker.operations(channel)
            exchange, _ = await broker.events(channel, "notifier.events", "analytics.events")
            async with queue.iterator() as messages:
                READY.touch()
                log.info("Очередь operations подключена")
                async for message in messages:
                    try:
                        async with message.process(requeue=True):
                            event = await process(engine, json.loads(message.body))
                            await broker.publish(exchange, event, "")
                        log.info("%s: %s", event["operation_id"], event["status"])
                    except Exception:
                        log.exception("Ошибка обработки операции")
                        await asyncio.sleep(1)
    finally:
        READY.unlink(missing_ok=True)
        await engine.dispose()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main())
