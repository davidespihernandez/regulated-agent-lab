# Step 14: agents that talk through Kafka (Redpanda)

**Goal:** split one question between two specialist agents that never call each other. They only read and
write messages on a Kafka-compatible broker (Redpanda), and one coordinator merges the answers.
Everything runs on the host: no Astro, no cloud. Moving it to Astro is a later step.

## What runs

```
              tasks.spec                      tasks.data
user ─► coordinator ──┬──────► specialist-spec ──┐        specialist-data ◄──┐
 (memory: SQLite)     └────────────────────────────────────────────────────►┘
                 ▲                      results (one shared topic)
                 └──────────────────────────┴────────────────────────────┘
tracer: a read-only consumer group on all three topics (the audit log)
```

| Piece | File | Job |
|---|---|---|
| Envelope + topics | `core/bus/messages.py` | One JSON shape for every message, with `session_id`, `correlation_id`, `task_id` |
| Kafka helpers | `core/bus/kafka.py` | Create topics, start producer/consumer (aiokafka) |
| Specialist | `core/bus/specialist.py` | Read a task, run the normal agent loop, publish the result. Keeps no state |
| Coordinator | `core/bus/coordinator.py` | Plan, send tasks, wait for results, merge. The only agent with memory |
| Memory | `core/bus/memory.py` | Conversation turns in SQLite (Postgres in Astro). Specialists never see it |
| Tracer | `core/bus/tracer.py` | Prints every message. Its own consumer group gets a *copy* of the traffic |

The specialists reuse the step 7 agent loop with narrower tool sets: `v1-spec` (only `search_spec`) and
`v1-data` (only `fhir_search`). A specialist cannot do the other one's job even if asked.

## Run it

```bash
docker run -d --name lab-redpanda -p 127.0.0.1:19092:19092 -p 127.0.0.1:9644:9644 \
  docker.redpanda.com/redpandadata/redpanda:latest redpanda start --overprovisioned --smp 1 \
  --memory 1G --reserve-memory 0M --node-id 0 --check=false \
  --kafka-addr internal://0.0.0.0:9092,external://0.0.0.0:19092 \
  --advertise-kafka-addr internal://lab-redpanda:9092,external://localhost:19092
uv add aiokafka                      # (with the proxy workaround if your network needs it)
# the HAPI server must be running and loaded (step 4), and Ollama up
export LAB_MODEL=gpt-oss:20b
uv run python steps/14_kafka_agents.py specialist spec     # terminal 1
uv run python steps/14_kafka_agents.py specialist data     # terminal 2
uv run python steps/14_kafka_agents.py ask "How does _has work, and how many patients are on the server?"
```

## Realistic questions, and when the coordinator chains steps

My first demo question ("how does `_has` work, and how many patients are there?") was contrived: two unrelated
halves, picked only so that both specialists had work. It showed the mechanics but not a reason to use a bus.
These are closer to what a FHIR developer asks. All answers were checked against the server with a direct query.

| Question | Plan chosen by the model | Answer | Server says |
|---|---|---|---|
| How many patients on the server were born before 1960? | `data` only (one task) | 9 | 9 |
| Which search parameter filters Encounters by date range, and how many Encounters started during 2023? | `spec` + `data`, in parallel | `date`; 235 | 235 |
| Which modifier searches Observations by code text, and how many have a code text containing "weight"? | `spec` + `data`, in parallel | `:text`; 877 | 877 |

Two honest points. The planner correctly used **one** specialist when one was enough. But for the last two it
chose **parallel** tasks, because the data specialist already knew the syntax: there was no real dependency, so
the bus bought nothing over the single agent of step 7.

**Chaining.** The coordinator can also run steps in order. The planner marks a task `after_previous: true`; the
coordinator then waits for the earlier tasks, appends their answers to that task's question, and sends it. If
the earlier step did not answer (abstained, failed, timed out), the dependent step is **not run**, instead of
letting a specialist guess without the input it was promised. The planner did not choose chaining on its own for
any of the questions above, so I tested that path with a **forced plan** (a mechanism test, not a planner test):

- `spec` answers "the modifier is `:text`" → that text travels inside the `data` task → `data` runs
  `code:text=weight` and gets 877 (it printed `stage 1: alone (spec)`, then `stage 2: alone (data)`).
- `spec` abstains ("I DON'T KNOW: ... does not contain any information about the colour of the HAPI logo") →
  `skipping data: the step before it did not produce an answer`, and the final answer says it found nothing.

Finding a question where the dependency is *real* is harder than it sounds with a model that already knows FHIR.
That is a useful result in itself: do not add agents to a design just because the diagram looks good.

## A traced question (real run, `gpt-oss:20b`)

```
+  1.5s  coordinator: memory: 0 earlier turn(s) loaded for session demo
+  7.5s  coordinator: plan (llm): spec: 'Explain how the _has search parameter works ...'; data: 'How many Patient resources ...'
+  7.6s  coordinator       -> tasks.spec  cid=14676dbb task=bfe32689
+  7.6s  coordinator       -> tasks.data  cid=14676dbb task=1ba02a93
+ 10.0s  specialist-data   -> results     status=answered model_calls=2 took=2.4s
            tools: fhir_search({"query": "_count=1", "resource_type": "Patient"})
            answer: There are 31 Patient resources ...
+ 26.0s  specialist-spec   -> results     status=answered model_calls=3 took=18.5s
            tools: search_spec(... "_has search parameter syntax"); search_spec(... "_has parameter example")
+ 35.9s  coordinator: memory: turn saved                       (final answer at 37.1 s)
```

Read it like this: the two tasks leave the coordinator in the same instant and run **in parallel**. The data
specialist finishes in 2.4 s and the spec specialist in 18.5 s, so the user waits for the slowest, not the sum.

## Concepts, with where to see them

- **Topic and partition.** `tasks.spec` is a log split in 3 partitions. The message key is the `correlation_id`,
  so all messages of one question land in the same partition and keep their order.
- **Consumer group.** `specialist-data` is a group. Start a second copy and Kafka splits the partitions between
  the two: that is how you scale. The tracer uses a different group, so it receives its own copy of everything.
- **Manual commit.** A specialist commits an offset only after publishing its result. If it dies before, Kafka
  redelivers the task. That is *at-least-once* delivery, so duplicates are possible.
- **Idempotency.** Test: the same task (same `task_id`) published twice. The specialist logged
  `duplicate dupt0001, skipped` and the results topic holds **one** result for it, not two.
- **Memory lives in one place.** A follow-up, "And how many of those patients are older than 65?", loaded 1 earlier
  turn, the planner sent a single task to the data specialist, and the answer was 12 patients (birthdate
  on or before 1961-12-18).

## Caveats (read before trusting it)

- **The plan is a model call and can be wrong.** If its JSON is invalid or names an unknown specialist, the
  coordinator falls back to sending the whole question to both. The trace prints `plan (llm)` or `plan (fallback)`.
  We have not measured planning quality yet; that needs the eval battery run through this path.
- **The coordinator's final answer is itself generated.** "Use only what the specialists said" is an instruction,
  not a guarantee, and I did not diff the merged `_has` answer against the specialist's full text claim by claim.
  Treat the merged answer as less checked than the specialist answers, which cite their tool calls.
- **The "already answered" set is in memory.** A restarted specialist forgets it. A real system stores task ids
  in a database (or uses Kafka transactions).
- **Delivery to a restarted specialist.** Workers start from the beginning of the topic if they have no committed
  offset, so a worker started *after* a task was sent still gets it. The coordinator's own timeout (240 s) covers a
  specialist that never comes back.
- **Two extra model calls per question** (plan, then merge) are the price of the coordinator. The first plan took
  about 6 s, the follow-up 1.4 s; I did not isolate why (model load and two specialists starting are candidates).
- **Leaked tool markup.** `gpt-oss` sometimes ends an answer with its own tool-call text (`【commentary to=functions...
  <|constrain|>json...`). I saw it in 3 of about 10 specialist answers. The next agent would read it as content, so
  `specialist.clean()` cuts it. Not re-run end to end after adding it; the string handling was tested alone.
- **Sizes of the sample:** two questions and one duplicate test. This shows the mechanics, not a benchmark.

## Next

Run the 22-case battery through the bus and compare with the direct loop (does Kafka cost accuracy or only
latency?), then move the specialists into Astro containers with their own broker.
