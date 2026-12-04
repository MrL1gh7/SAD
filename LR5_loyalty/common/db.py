import os

from sqlalchemy import (Column, DateTime, Index, MetaData, Numeric, Table, Text,
                        text)
from sqlalchemy.ext.asyncio import create_async_engine

metadata = MetaData()
accounts = Table(
    "accounts", metadata,
    Column("customer_id", Text, primary_key=True),
    Column("balance", Numeric(), nullable=False),
)
operations = Table(
    "operations", metadata,
    Column("operation_id", Text, primary_key=True),
    Column("type", Text, nullable=False),
    Column("customer_id", Text, nullable=False),
    Column("store_id", Text, nullable=False),
    Column("check_number", Text, nullable=False),
    Column("amount", Numeric(), nullable=True),
    Column("points_delta", Numeric(), nullable=False),
    Column("balance_after", Numeric(), nullable=False),
    Column("status", Text, nullable=False),
    Column("reject_reason", Text),
    Column("occurred_at", DateTime(timezone=True), nullable=False),
    Column("processed_at", DateTime(timezone=True), nullable=False),
)
Index("operations_check", operations.c.check_number)
Index("operations_history", operations.c.customer_id, operations.c.processed_at)

EVENT_FIELDS = (
    "operation_id", "type", "customer_id", "store_id", "status",
    "points_delta", "balance_after", "reject_reason", "processed_at",
)


def make_engine():
    return create_async_engine(os.environ["DATABASE_URL"], pool_pre_ping=True)


async def prepare_schema(conn):
    await conn.run_sync(metadata.create_all)
    # Обновляем тип баллов в базе от предыдущей версии, сохраняя записи.
    old_columns = await conn.execute(text("""
        SELECT table_name, column_name FROM information_schema.columns
        WHERE table_schema = current_schema() AND data_type = 'bigint'
          AND (table_name, column_name) IN (
              ('accounts', 'balance'), ('operations', 'points_delta'),
              ('operations', 'balance_after')
          )
    """))
    for table, column in old_columns:
        await conn.execute(text(f'ALTER TABLE "{table}" ALTER COLUMN "{column}" TYPE NUMERIC'))


def event_from(row):
    event = {name: row[name] for name in EVENT_FIELDS}
    event["points_delta"] = int(event["points_delta"])
    event["balance_after"] = int(event["balance_after"])
    event["processed_at"] = event["processed_at"].isoformat()
    return event
