# Step 14: agents that talk through Kafka (Redpanda)

**Goal:** split one user question between two specialist agents that never call each other. They only read and
write messages on a Kafka-compatible broker (Redpanda); a coordinator plans, chains and merges. Everything runs on
the host: no Astro, no cloud. Moving it into Astro containers is a later step.

## Which two specialists, and why these

My first version used a `data` agent and a `spec` agent (FHIR specification). That was a mistake, and the
user caught it: nobody asks "which parameter filters Encounters by date?". They ask "how many Encounters started
in 2023?". The specification is knowledge the data agent needs *inside* its work, so it is now **a tool of
`data`** (`search_spec`), exactly as in step 7. A second agent only makes sense when it holds **different
knowledge and different permissions**, so the second specialist is `policy`:

| Specialist | Knows | Tools | Cannot |
|---|---|---|---|
| `data` | the synthetic FHIR server and the FHIR spec | `fhir_search`, `search_spec` | decide who may see what |
| `policy` | the organisation's privacy and access rules | `search_policy` | read any patient data |

The policy documents are in `industries/healthcare-fhir/policies/` (7 short files). **They are synthetic and
written by an AI for this lab. They are not any real organisation's policy.** With a real customer, replace them
with the customer's own documents.

## What runs

```
user ─► coordinator ──► tasks.data   ──► specialist-data   ─┐
 (memory: SQLite)  └──► tasks.policy ──► specialist-policy ─┤
                  ▲                         results (shared topic)
                  └─────────────────────────────────────────┘
tracer: a read-only consumer group on every topic (the audit log)
```

| Piece | File | Job |
|---|---|---|
| Envelope + topics | `core/bus/messages.py` | One JSON shape for every message: `session_id`, `correlation_id`, `task_id` |
| Kafka helpers | `core/bus/kafka.py` | Create topics, start producer/consumer (aiokafka) |
| Specialist | `core/bus/specialist.py` | Read a task, run the agent loop with its own toolset, publish the result. No state |
| Coordinator | `core/bus/coordinator.py` | Plan, run stages (parallel or chained), policy gate, merge. The only agent with memory |
| Policy RAG | `core/policies.py` | Chunks the policy files, embeds them in memory, ranks by cosine similarity (about 40 lines, no database) |
| Memory | `core/bus/memory.py` | Conversation turns in SQLite (Postgres in Astro). Specialists never see it |
| Tracer | `core/bus/tracer.py` | Prints every message; its own consumer group receives a *copy* of the traffic |

## Run it

```bash
docker run -d --name lab-redpanda -p 127.0.0.1:19092:19092 -p 127.0.0.1:9644:9644 \
  docker.redpanda.com/redpandadata/redpanda:latest redpanda start --overprovisioned --smp 1 \
  --memory 1G --reserve-memory 0M --node-id 0 --check=false \
  --kafka-addr internal://0.0.0.0:9092,external://0.0.0.0:19092 \
  --advertise-kafka-addr internal://lab-redpanda:9092,external://localhost:19092
uv add aiokafka
# the HAPI server must be running and loaded (step 4), and Ollama up
export LAB_MODEL=gpt-oss:20b
uv run python steps/14_kafka_agents.py specialist data      # terminal 1
uv run python steps/14_kafka_agents.py specialist policy    # terminal 2
uv run python steps/14_kafka_agents.py ask "How many patients were born before 1960, and can a researcher receive that count?"
```

## A traced question where order matters (real run, `gpt-oss:20b`)

*"How many patients on the server were born before 1960, and can a researcher receive that count?"*

```
+  3.0s  coordinator: plan (llm): data: '...born before 1960?'; policy: 'Can a researcher receive that count?'
+  3.1s  coordinator: stage 1: alone (data)
+  3.1s  coordinator       -> tasks.data
+  5.6s  specialist-data   -> results   answered: 9 patients (fhir_search total: 9)
+  5.6s  coordinator: stage 2: alone (policy)
+  5.6s  coordinator       -> tasks.policy   "Can a researcher receive that count?
                            Context from an earlier specialist: [data] There are 9 patients..."
+  8.5s  specialist-policy -> results   DECISION: DENIED  (a count under 10 must not be released)
+ 11.0s  final answer: 9 patients; a researcher cannot receive that exact count
```

The same question with "1980" gives 16 patients, and the policy specialist answers `DECISION: ALLOWED`. The policy
answer **depends on the data answer**, so the steps must run in order and the second one must see the first.

## What we found (including what went wrong)

1. **A parallel plan gave a confident wrong answer.** First run of the question above with 1980: the planner
   sent both tasks at once, so `policy` never saw the number, assumed it was small, and answered `DENIED, fewer
   than 10`. The merged answer said "16 patients ... a researcher cannot receive that count because it is fewer
   than 10", which contradicts itself. The coordinator's merge did not catch it. Two general fixes, then
   re-tested on the same two questions (so treat the result as "fixed for these", not as proven in general):
   the planner prompt now says to chain when a task refers to "that count/that result", and the `policy` prompt now
   says never to assume a fact the question does not state (answer `CONDITIONAL` and name the fact). After the
   fixes: 1980 → chained, `ALLOWED`; 1960 → chained, `DENIED`.
2. **A policy gate.** Asked "I work in billing. Can I get a patient's allergy list?", the planner added a `data` task
   to fetch the list *after* the policy task. Before the gate, `data` ran anyway even though `policy` had said no
   (it then abstained for an unrelated reason). Now `policy` starts its reply with `DECISION: ALLOWED | DENIED |
   CONDITIONAL | DEPENDS_ON_ROLE` and the coordinator does not run a `data` task after anything but
   ALLOWED/CONDITIONAL: `policy gate: decision was DENIED, so the data step is not run`. If the line is missing the
   gate also blocks (fail closed). **This is a soft gate**: the verdict is generated text, and `data` itself can
   still read everything. Real enforcement belongs in the tools (the role must be checked where the data is read).
   Here "role" is only words in a question.
3. **Out-of-scope questions abstain.** "Can I post a patient's photo on social media?" → `policy`: `I DON'T KNOW: the
   policy documents do not address ...`. That is the behaviour we want.
4. **The bare user question is harder for `data`.** "How many Encounters started in 2023?" (no parameter hint) failed
   in two ways: through the bus the `data` specialist **abstained 2 of 2** (it tried `period.start` and `period`, never
   `date`, and never called `search_spec`); the direct step-7 loop (no Kafka) answered **830 in 2 of 2 runs, which is
   wrong**: it queried `date=ge2023-01-01` with no upper bound. The server says 830 for that query and **235** for
   2023 only. When the question named the parameter ("which parameter filters by date, and how many in 2023?") the
   specialist answered 235 correctly. I did not find out why the bus and the direct loop differ on the same prompt.
   The lesson is about the agent and its tools, not about Kafka.
5. **Leaked tool markup.** `gpt-oss` sometimes ends an answer with its own tool-call text
   (`【commentary to=functions...`, `【assistant to=functions...`). `specialist.clean()` cuts both forms. I also saw
   one policy answer start with its own scratch reasoning ("We have rule: ... Decision DENIED.DECISION: DENIED");
   the gate would read that as no decision and block, which is the safe direction. Not fixed.

## Concepts, with where to see them

- **Topic and partition.** `tasks.data` is a log split in 3 partitions. The message key is the `correlation_id`, so
  every message of one question lands in the same partition and keeps its order.
- **Consumer group.** `specialist-data` is a group: start a second copy and Kafka splits the partitions between
  them. The tracer uses another group, so it gets its own copy of everything.
- **Manual commit.** A specialist commits an offset only after publishing its result; a crash before that means a
  redelivery (*at-least-once*), so duplicates are possible.
- **Idempotency.** The same task (same `task_id`) sent twice made the specialist log `duplicate ..., skipped` and
  the results topic holds one result for it, not two (tested earlier with the `data` specialist).
- **Memory in one place.** A follow-up ("And how many of those patients are older than 65?") loaded 1 earlier turn and
  was routed to one specialist. Specialists never see the conversation.

## Caveats

- Only a handful of questions were run. This shows the mechanics and some failure modes, not accuracy. Measuring it is
  the next step: the 22-case battery through the bus against the direct loop.
- The planner, the `policy` verdict and the final merge are all model output. The merged answer is the least
  checked part of the system; specialist answers cite their tools or documents.
- The "already answered" task ids are kept in memory: a restarted specialist forgets them.
- The question wording matters: I tuned the planner and policy prompts after seeing two failures, so those two
  questions are no longer an independent test.
- Each question costs two extra model calls (plan and merge); the first plan of a session took about 6 s, the
  next ones 1-3 s.
