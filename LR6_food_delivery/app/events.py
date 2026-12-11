import asyncio
from dataclasses import dataclass

from app.db import OrderStatus


@dataclass(frozen=True)
class OrderStatusChanged:
    order_id: int
    status: OrderStatus
    cancel_reason: str | None = None


status_lock = asyncio.Lock()
_subscribers: dict[int, set[asyncio.Queue[OrderStatusChanged]]] = {}


def subscribe(order_id):
    queue = asyncio.Queue()
    _subscribers.setdefault(order_id, set()).add(queue)
    return queue


def unsubscribe(order_id, queue):
    if order_id in _subscribers:
        queues = _subscribers[order_id]
        queues.discard(queue)
        if not queues:
            del _subscribers[order_id]


def publish(event):
    for queue in _subscribers.get(event.order_id, ()):
        queue.put_nowait(event)
