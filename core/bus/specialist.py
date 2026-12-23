"""A specialist: waits for tasks on its own topic, runs the usual agent loop, publishes the result.

It keeps no conversation. Everything it needs to answer is inside the task message. That is what makes it
safe to run two copies of it, or to restart it.
"""

import asyncio
import json
import os
import re
import time

from core import agent
from core.bus import kafka
from core.bus.messages import TOPIC_RESULTS, TOPIC_TASKS, Envelope

# What each specialist is allowed to use. `data` also gets the FHIR spec search: the spec is a tool it uses
# to build correct queries, not a separate agent (a user never asks "which parameter filters by date").
# LAB_DATA_TOOLSET lets a deployment drop the spec search (v1-data = fhir_search only), e.g. when the specialist cannot
# reach the vector store (step 24). The default is unchanged.
TOOLSET = {"data": os.environ.get("LAB_DATA_TOOLSET", "v1"), "policy": "policy"}


def clean(answer: str) -> str:
    """gpt-oss sometimes leaks its tool-call markup into the reply ("...【commentary|assistant to=functions.fhir_search
    <|constrain|>json<|message|>{...}"). It is not part of the answer, and the next agent would read it as text."""
    return re.split(r"【(?:commentary|assistant)|<\|", answer, maxsplit=1)[0].rstrip()


async def run_specialist(name: str, model: str) -> None:
    topic = TOPIC_TASKS[name]
    consumer = await kafka.start_consumer(topic, group_id=f"specialist-{name}", from_start=True)
    producer = await kafka.start_producer()
    done: set[str] = set()  # task ids already answered. In memory only: enough for the lab (see the docs)
    print(f"[specialist-{name}] listening on {topic}, toolset={TOOLSET[name]}, model={model}", flush=True)
    try:
        async for msg in consumer:
            task = Envelope.decode(msg.value)
            if task.task_id in done:
                print(f"[specialist-{name}] duplicate {task.task_id}, skipped", flush=True)
            else:
                started = time.time()
                # agent.run blocks for seconds (it calls Ollama), so it runs in a thread: the event loop
                # must keep sending heartbeats to Kafka meanwhile.
                result = await asyncio.to_thread(
                    agent.run, task.payload["question"], model=model, toolset=TOOLSET[name], verbose=False,
                    role=task.payload.get("role")
                )
                reply = Envelope(
                    task.session_id, task.correlation_id, task.task_id, "result", f"specialist-{name}",
                    {
                        "specialist": name,
                        "status": result.status,
                        "answer": clean(result.answer),
                        "tool_calls": [f"{s.tool}({json.dumps(s.arguments)})" for s in result.steps],
                        "model_calls": result.model_calls,
                        "seconds": round(time.time() - started, 1),
                    },
                )
                await kafka.publish(producer, TOPIC_RESULTS, reply)
                done.add(task.task_id)
            await consumer.commit()  # "this message is finished": a crash before this line means a redelivery
    finally:
        await consumer.stop()
        await producer.stop()
