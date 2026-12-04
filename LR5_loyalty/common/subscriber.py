import asyncio
import json
import logging
from contextlib import asynccontextmanager, suppress

from common import broker

log = logging.getLogger(__name__)


def lifespan_for(queue_name, handle_event):
    @asynccontextmanager
    async def lifespan(app):
        connection = await broker.connect()
        async with connection:
            channel = await connection.channel()
            await channel.set_qos(prefetch_count=1)
            _, (queue,) = await broker.events(channel, queue_name)
            # Учитываем обработанные идентификаторы до перезапуска сервиса.
            seen = set()

            async def consume():
                async with queue.iterator() as messages:
                    async for message in messages:
                        try:
                            async with message.process():
                                event = json.loads(message.body)
                                operation_id = event["operation_id"]
                                if operation_id not in seen:
                                    await handle_event(event)
                                    seen.add(operation_id)
                        except Exception:
                            log.exception("Ошибка обработки события")

            task = asyncio.create_task(consume())
            try:
                yield
            finally:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task

    return lifespan
