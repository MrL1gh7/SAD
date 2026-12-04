import asyncio
import logging
from contextlib import asynccontextmanager
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import FastAPI, HTTPException, Request
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select, text

from common import broker, db

log = logging.getLogger(__name__)
Identifier = Annotated[str, Field(min_length=1, max_length=120)]


class Operation(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    operation_id: Identifier
    type: Literal["purchase", "return", "redeem"]
    customer_id: Identifier
    store_id: Identifier
    check_number: Identifier
    occurred_at: AwareDatetime
    amount: Annotated[Decimal, Field(gt=0)] | None = None
    points: Annotated[int, Field(strict=True, gt=0)] | None = None

    @model_validator(mode="after")
    def check_fields(self):
        if len(self.operation_id.encode("utf-8")) > 255:
            raise ValueError("operation_id слишком длинный для RabbitMQ")
        if self.type == "return":
            if "amount" in self.model_fields_set:
                raise ValueError("У возврата нет поля amount")
        elif self.amount is None:
            raise ValueError("Укажите сумму чека amount")

        if self.type == "redeem":
            if self.points is None:
                raise ValueError("Укажите число баллов points")
        elif "points" in self.model_fields_set:
            raise ValueError("Поле points разрешено только для redeem")
        return self


@asynccontextmanager
async def lifespan(app):
    engine = db.make_engine()
    try:
        connection = await broker.connect()
        async with connection:
            channel = await connection.channel(
                publisher_confirms=True, on_return_raises=True
            )
            app.state.exchange, _ = await broker.operations(channel)
            app.state.broker = connection
            app.state.engine = engine
            yield
    finally:
        await engine.dispose()


app = FastAPI(title="Бонусная программа", lifespan=lifespan)


@app.post("/operations", status_code=202)
async def accept(operation: Operation, request: Request):
    try:
        await broker.publish(
            request.app.state.exchange,
            operation.model_dump(mode="json", exclude_none=True),
            "operation",
        )
    except Exception as error:
        log.warning("Операция не опубликована: %s", error)
        raise HTTPException(503, "Брокер не подтвердил операцию") from error
    return {"operation_id": operation.operation_id}


@app.get("/operations/{operation_id}")
async def get_operation(operation_id: str, request: Request):
    async with request.app.state.engine.connect() as conn:
        row = (await conn.execute(select(db.operations).where(
            db.operations.c.operation_id == operation_id
        ))).mappings().one_or_none()
    if row is None:
        raise HTTPException(404, "Операция ещё не обработана")
    return db.event_from(row)


@app.get("/accounts/{customer_id}")
async def get_account(customer_id: str, request: Request):
    # Один снимок данных для баланса и списка операций.
    async with request.app.state.engine.connect() as conn:
        await conn.execution_options(isolation_level="REPEATABLE READ")
        balance = await conn.scalar(select(db.accounts.c.balance).where(
            db.accounts.c.customer_id == customer_id
        ))
        if balance is None:
            raise HTTPException(404, "Бонусный счёт не найден")
        rows = (await conn.execute(select(db.operations).where(
            db.operations.c.customer_id == customer_id
        ).order_by(
            db.operations.c.processed_at.desc(), db.operations.c.operation_id.desc()
        ).limit(20))).mappings()
        return {
            "customer_id": customer_id,
            "balance": int(balance),
            "operations": [db.event_from(row) for row in rows],
        }


@app.get("/health")
async def health(request: Request):
    try:
        async with asyncio.timeout(3):
            async with request.app.state.engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
            async with request.app.state.broker.channel() as channel:
                await channel.declare_queue("operations", passive=True)
    except Exception as error:
        raise HTTPException(503, "База данных или брокер недоступны") from error
    return {"status": "ok"}
