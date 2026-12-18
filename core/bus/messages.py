"""The envelope every Kafka message of the lab uses, and the topic names.

Kafka only moves bytes. We agree on one JSON shape so that any agent can read any message.
The three ids answer three different questions:

- session_id:     which conversation is this?        (the coordinator's memory key)
- correlation_id: which user question is this?       (ties the tasks and results of one question together)
- task_id:        which unit of work is this?        (lets a specialist ignore a redelivered duplicate)
"""

import json
import os
import time
import uuid
from dataclasses import asdict, dataclass, field

BOOTSTRAP = os.environ.get("KAFKA_BOOTSTRAP", "localhost:19092")

# One topic per specialist for tasks, one shared topic for results.
TOPIC_TASKS = {"data": "tasks.data", "policy": "tasks.policy"}
TOPIC_RESULTS = "results"
ALL_TOPICS = [*TOPIC_TASKS.values(), TOPIC_RESULTS]


def new_id() -> str:
    return uuid.uuid4().hex[:8]


@dataclass
class Envelope:
    session_id: str
    correlation_id: str
    task_id: str
    kind: str  # "task" | "result"
    sender: str  # "coordinator" | "specialist-spec" | "specialist-data"
    payload: dict
    ts: float = field(default_factory=time.time)

    def encode(self) -> bytes:
        return json.dumps(asdict(self)).encode()

    @classmethod
    def decode(cls, raw: bytes) -> "Envelope":
        return cls(**json.loads(raw))
