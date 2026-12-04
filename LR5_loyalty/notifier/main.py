import asyncio
import logging
import os
import random

from fastapi import FastAPI

from common.subscriber import lifespan_for

minimum = int(os.getenv("MIN_DELAY_MS", "200"))
maximum = int(os.getenv("MAX_DELAY_MS", "1500"))
unsubscribed = {item.strip() for item in os.getenv("UNSUBSCRIBED", "").split(",")}
notifications = {}
received = sent = 0
log = logging.getLogger("uvicorn.error")


async def notify(event):
    global received, sent
    received += 1
    customer = event["customer_id"]
    if customer in unsubscribed:
        return

    delta = event["points_delta"]
    action = "Начислено" if event["type"] == "purchase" else "Списано"
    if event["status"] == "rejected":
        text = f"Операция отклонена: {event['reject_reason']}"
    else:
        text = f"{action} {abs(delta)} баллов, баланс {event['balance_after']}"
    await asyncio.sleep(random.randint(minimum, maximum) / 1000)
    notifications.setdefault(customer, []).append({
        "operation_id": event["operation_id"], "text": text
    })
    sent += 1
    log.info("%s: %s", customer, text)


app = FastAPI(title="Уведомления", lifespan=lifespan_for("notifier.events", notify))


@app.get("/notifications")
async def get_notifications(customer_id: str):
    return notifications.get(customer_id, [])


@app.get("/stats")
async def stats():
    return {"received": received, "sent": sent}
