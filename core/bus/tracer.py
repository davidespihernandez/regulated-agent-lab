"""A read-only observer of the three topics. It has its own consumer group, so Kafka gives it a COPY of every
message: watching the traffic does not take anything away from the agents. This is the audit log of the lab."""

import time

from core.bus import kafka
from core.bus.messages import ALL_TOPICS, Envelope


def _line(topic: str, env: Envelope, t0: float) -> str:
    p = env.payload
    head = f"+{env.ts - t0:6.1f}s  {env.sender:<17} -> {topic:<11} cid={env.correlation_id} task={env.task_id}"
    if env.kind == "task":
        return f"{head}\n            question: {p['question']}"
    tools = "; ".join(p.get("tool_calls", [])) or "(no tool calls)"
    return (f"{head}\n            status={p['status']} model_calls={p.get('model_calls')} took={p.get('seconds')}s"
            f"\n            tools: {tools}\n            answer: {p['answer'][:300]}")


async def trace(stop, t0: float | None = None) -> None:
    """Print every message until `stop` (an asyncio.Event) is set."""
    import asyncio

    consumer = await kafka.start_consumer(*ALL_TOPICS, group_id=f"tracer-{int(time.time()*1000)}", from_start=False)
    t0 = t0 or time.time()
    try:
        while not stop.is_set():
            try:
                msg = await asyncio.wait_for(consumer.getone(), timeout=0.5)
            except TimeoutError:
                continue
            print(_line(msg.topic, Envelope.decode(msg.value), t0), flush=True)
    finally:
        await consumer.stop()
