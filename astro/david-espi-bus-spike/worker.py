"""A worker that lives as long as the blueprint: takes a task from the bus, answers on the bus."""
import asyncio
import json
import os
import socket

from aiokafka import AIOKafkaConsumer, AIOKafkaProducer

from busutil import RESULTS, TASKS, ensure_topics

BOOTSTRAP = os.environ["KAFKA_BOOTSTRAP"]


async def main() -> None:
    waited = await ensure_topics(BOOTSTRAP)
    print(f"[worker] broker {BOOTSTRAP} ready after {waited:.0f}s; env names starting with KNOWLEDGE_: "
          f"{sorted(k for k in os.environ if k.startswith('KNOWLEDGE_'))}", flush=True)
    consumer = AIOKafkaConsumer(TASKS, bootstrap_servers=BOOTSTRAP, group_id="spike-worker", auto_offset_reset="earliest")
    producer = AIOKafkaProducer(bootstrap_servers=BOOTSTRAP)
    await consumer.start()
    await producer.start()
    try:
        async for msg in consumer:
            task = json.loads(msg.value)
            print(f"[worker] task {task['id']}: {task['text']!r}", flush=True)
            reply = {"id": task["id"], "echo": task["text"].upper(), "worker_host": socket.gethostname(),
                     "worker_knowledge_env": sorted(k for k in os.environ if k.startswith("KNOWLEDGE_"))}
            await producer.send_and_wait(RESULTS, json.dumps(reply).encode())
    finally:
        await consumer.stop()
        await producer.stop()


asyncio.run(main())
