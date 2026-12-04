import json
import os

import aio_pika
from pamqp.commands import Basic


async def connect():
    return await aio_pika.connect_robust(os.environ["RABBITMQ_URL"], timeout=5)


async def quorum_queue(channel, name):
    return await channel.declare_queue(
        name, durable=True, arguments={"x-queue-type": "quorum"}
    )


async def operations(channel):
    exchange = await channel.declare_exchange("loyalty", "direct", durable=True)
    queue = await quorum_queue(channel, "operations")
    await queue.bind(exchange, routing_key="operation")
    return exchange, queue


async def events(channel, *names):
    exchange = await channel.declare_exchange("loyalty.events", "fanout", durable=True)
    queues = []
    for name in names:
        queue = await quorum_queue(channel, name)
        await queue.bind(exchange, routing_key="")
        queues.append(queue)
    return exchange, queues


async def publish(exchange, data, routing_key):
    message = aio_pika.Message(
        json.dumps(data).encode("utf-8"),
        message_id=data["operation_id"],
        content_type="application/json",
        delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
    )
    confirmation = await exchange.publish(
        message, routing_key=routing_key, mandatory=True, timeout=5
    )
    if not isinstance(confirmation, Basic.Ack):
        raise RuntimeError("Брокер не подтвердил публикацию")
