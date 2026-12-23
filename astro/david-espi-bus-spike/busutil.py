"""Shared by the agent and the worker: wait for the broker, create the topics."""
import asyncio
import time

from aiokafka.admin import AIOKafkaAdminClient, NewTopic
from aiokafka.errors import TopicAlreadyExistsError

TASKS, RESULTS = "spike.tasks", "spike.results"


async def ensure_topics(bootstrap: str, wait_s: float = 90) -> float:
    """Retry until the broker answers (it starts at the same time as we do). Returns seconds waited."""
    start = time.time()
    while True:
        admin = AIOKafkaAdminClient(bootstrap_servers=bootstrap)
        try:
            await admin.start()
            for name in (TASKS, RESULTS):
                try:
                    await admin.create_topics([NewTopic(name, num_partitions=1, replication_factor=1)])
                except TopicAlreadyExistsError:
                    pass
            return time.time() - start
        except Exception as e:  # noqa: BLE001 - broker not ready yet, any connection error
            if time.time() - start > wait_s:
                raise RuntimeError(f"broker {bootstrap} not reachable after {wait_s:.0f}s: {e}") from e
            await asyncio.sleep(2)
        finally:
            try:
                await admin.close()
            except Exception:  # noqa: BLE001
                pass
