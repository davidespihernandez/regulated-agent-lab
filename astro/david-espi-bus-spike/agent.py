"""The one user-facing agent. It has no model: it sends a task over the bus and reports what came back."""
import asyncio
import json
import os
import socket
import time
import uuid

from aiokafka import AIOKafkaConsumer, AIOKafkaProducer, TopicPartition
from astropods_adapter_core import serve

from busutil import RESULTS, TASKS, ensure_topics

# Astro injects the address of each custom container as KNOWLEDGE_<UPPER(key)>_HOST / _PORT.
BOOTSTRAP = f"{os.environ.get('KNOWLEDGE_SPIKEBUS_HOST', '?')}:{os.environ.get('KNOWLEDGE_SPIKEBUS_PORT', '?')}"


async def round_trip(text: str, timeout: float = 30) -> str:
    waited = await ensure_topics(BOOTSTRAP, wait_s=60)
    task_id = uuid.uuid4().hex[:8]
    producer = AIOKafkaProducer(bootstrap_servers=BOOTSTRAP)
    consumer = AIOKafkaConsumer(bootstrap_servers=BOOTSTRAP, auto_offset_reset="earliest")
    await producer.start()
    await consumer.start()
    try:
        part = TopicPartition(RESULTS, 0)
        consumer.assign([part])
        await consumer.seek_to_beginning(part)
        t0 = time.time()
        await producer.send_and_wait(TASKS, json.dumps({"id": task_id, "text": text}).encode())
        deadline = t0 + timeout
        while time.time() < deadline:
            batch = await consumer.getmany(part, timeout_ms=1000)
            for msg in batch.get(part, []):
                reply = json.loads(msg.value)
                if reply["id"] == task_id:
                    return (f"round trip through the bus: {1000 * (time.time() - t0):.0f} ms\n"
                            f"agent host: {socket.gethostname()}  bus address used: {BOOTSTRAP}\n"
                            f"agent env names KNOWLEDGE_*: {sorted(k for k in os.environ if k.startswith('KNOWLEDGE_'))}\n"
                            f"reply from the worker: {json.dumps(reply)}")
        return f"TIMEOUT: no reply from the worker in {timeout:.0f} s (bus {BOOTSTRAP}, topics ready after {waited:.0f}s)"
    finally:
        await producer.stop()
        await consumer.stop()


class SpikeAgent:
    name = "david-espi-bus-spike"

    async def stream(self, prompt, hooks, options):
        try:
            hooks.on_chunk(await round_trip(prompt.strip() or "hello"))
            hooks.on_finish()
        except Exception as e:  # on_finish must not follow on_error
            hooks.on_error(e)

    def get_config(self) -> dict:
        return {"system_prompt": "spike", "models": ["none"], "tools": []}


serve(SpikeAgent())
