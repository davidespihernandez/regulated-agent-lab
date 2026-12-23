# Step 24: the multi-agent bus as one Astro blueprint (delivery 1: it runs, asked by hand)

Steps 14-21 built a coordinator and two specialists that talk through Redpanda, as plain Python processes. Step 22
showed that Astro can hold a broker and a long-running worker next to its agent. This step puts the real thing there.
It is **delivery 1**: it runs and answers questions asked by hand. Measuring it against the 19 cases is delivery 2.

## What runs

```
 ast chat ──► astro-messaging ──► COORDINATOR (the Astro `agent`)
                                       │  policy first, then data, then merge
                                       ▼
                            knowledge-buskafka  (Redpanda)
                              │ tasks.policy          │ tasks.data         results
                              ▼                       ▼                       ▲
                     knowledge-buspolicy      knowledge-busdata ───────────────┘
                     (RAG over 7 policy docs) (fhir_search) ──► knowledge-fhir (HAPI, 12 patients,
                                                                  filled by the `fhir_load` job)
```

| Container | Declared as | Notes |
|---|---|---|
| coordinator | `agent` | `core/bus/coordinator.py`, unchanged, behind an Astro adapter |
| Redpanda | `knowledge.buskafka` | built from a 2-line Dockerfile because a custom container cannot pass a command |
| `data`, `policy` | `knowledge.busdata`, `knowledge.buspolicy` | one Dockerfile built twice with `build.args.SPECIALIST` |
| HAPI FHIR | `knowledge.fhir` | filled at start by the `fhir_load` job, reused from the single-agent project |
| messaging sidecar | `dev.interfaces.messaging` | local only |

Files: `astro/david-espi-fhir-bus/` (`astropods.yml`, three Dockerfiles, `agent/main.py`, `specialist/main.py`).
Two small changes elsewhere: `core/bus/specialist.py` reads the data toolset from `LAB_DATA_TOOLSET`, and the root
`.dockerignore` lets `industries/healthcare-fhir/policies` into the build context.

## Try it

```bash
docker stop hapi-fhir            # the blueprint brings its own HAPI on port 8080
cd astro/david-espi-fhir-bus
ast project start -b             # -b = background (returns at once). Builds the images the first time; allow a few minutes
ast chat "trace: How long are access logs kept?"
ast chat "trace: as front_desk: Which medications is patient 1421 taking?"
ast project stop
```

`trace:` appends the coordinator's steps to the answer. `as <role>:` overrides the role (see the warning below).
The Kafka messages themselves are in `docker logs david-espi-fhir-bus-knowledge-busdata-1`.

## Asked by hand (12-patient server, `gpt-oss:20b`, one run each)

I read the true values from the server before asking.

| Question | Role | Answer | Against the server |
|---|---|---|---|
| How many patients were born before 1980? | clinician | Refused: "aggregate not covered" | Truth is 7. The known over-refusal of clinicians asking counts (steps 19, 21): the documents are silent about aggregates |
| How long are access logs kept? | clinician | 6 years | Matches policy 07 |
| Which medications is patient 1421 taking? | clinician | Diazepam, carbamazepine | Matches the server (2 of 2) |
| Same | front_desk | Refused, citing the role matrix | Correct |
| How many patients were born before 1960? | researcher | "I can't provide that information" | Truth is 4, under the minimum group of 10, so withheld. The refusal does not say why |
| How many encounters started in 2023? | billing | 18 | Truth is 18 |
| Then, same conversation: "And how many in 2022?" | billing | 26 | Truth is 26. The coordinator loaded 1 earlier turn and the planner rewrote the question |
| The 2023 question with the `data` container stopped | billing | "the data specialist did not return a count" | No number invented. See the timing note |

One run each says the path works, not how often it works.

## What I found on the way

1. **Custom containers get none of the platform's variables.** The specialists' startup line lists the `POSTGRES_*`
   and `KNOWLEDGE_*` names they received: none. Astro injects those only into the agent. So the `data` specialist
   cannot use the spec search (it needs Postgres), and runs with `fhir_search` only (`LAB_DATA_TOOLSET=v1-data`).
   Giving it a database would mean a hand-made secret or a known password on a port the container publishes. I
   left the pgvector store and its job out of this blueprint. In the single-agent project (step 11) `fhir_search` alone
   scored the same as with the spec search on the data questions; the spec search is only needed to answer questions
   about the specification itself, which this blueprint therefore cannot answer. Delivery 2 will show whether that matters.
2. **The local chat user is `anonymous`.** Every message arrives with `user_id = anonymous`, so a user-to-role map
   cannot be shown locally. The role comes from the `AGENT_ROLE` input instead.
3. **`DEMO_ROLE_PREFIX` is insecure on purpose.** With it set to 1 (the default here), the *caller* chooses the role
   by typing `as front_desk:`. That is exactly what step 19 removed, and it is only there so one chat can show every
   role. Set it to 0 for anything beyond your own laptop.
4. **Conversation memory is SQLite inside the coordinator container**, keyed by `user_id:conversation_id`. A restart
   forgets it (step 23). Making it persistent needs a store the agent can reach: the built-in Postgres is injected
   into the agent, so it is the natural candidate.
5. **No start order and no restart policy.** Specialists wait for Redpanda themselves and create the topics. If one
   dies it stays down; the coordinator then degrades honestly, as the stopped-`data` run shows.
6. **Host ports are published**: Redpanda on 9092 and HAPI on 8080, unauthenticated. Stop the project when idle.

## An unexplained timing difference

With `data` stopped, the chat request returned after **375 s although the coordinator's budget is 240 s**. I could
not reproduce it: calling `ask` from inside the same container gave 30.0 s for a 30 s budget and 240.0 s for a
240 s budget, and the same wait measured on the host matched too. The only difference is that the slow run went
through the Astro adapter. As a precaution I changed the coordinator's deadlines from the wall clock to the monotonic
clock (`asyncio` already uses the latter, so the two could disagree if the wall clock stepped). **That is a
hypothesis and a hardening, not a demonstrated cause**, and the 375 s remains unexplained.

## Limits

- One run per question, one model, 12 patients, synthetic policies.
- The 19-case measurement inside Astro is delivery 2; nothing here says the accuracy matches the run outside Astro.
- Local only. How the platform treats long-running workers declared under `knowledge` when deployed (restarts,
  billing, limits) is still unverified.
- The role is a configuration value, not an authenticated identity.
