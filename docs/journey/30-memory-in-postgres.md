# Step 30: the coordinator's memory in Astro's Postgres

Step 23 showed that Astro stores the chat but does not give the agent its history, so the agent must keep its own
memory. Until now the coordinator kept it in a SQLite file inside its container, lost whenever the container is
recreated. Step 29 showed the coordinator can reach Astro's Postgres sidecar. This step uses it.

## What changed

`core/bus/memory.py` now has two backends behind the same functions (`load`, `append`) plus two for privacy:

| | |
|---|---|
| **Postgres** | Used when `POSTGRES_HOST` is set, i.e. when the `busmemory` sidecar is attached. Data lives in a volume. |
| **SQLite** | Otherwise. Plain Python on your machine keeps working with no database. |
| `LAB_MEMORY` | `auto` (default), `sqlite` or `postgres`, as an input of the blueprint. |
| `forget(session_id)` | Deletes one conversation. |
| `purge(days)` | Deletes every turn older than N days. |

The memory key is the session id `user_id:conversation_id` (built by the Astro adapter), so one user cannot load
another user's conversation, and one user's two conversations are separate. Specialists never see it.

## The test

Same sequence twice, through the Astro chat, with the whole project stopped and started in between (which removes
every container; only volumes survive). 12 synthetic patients, role `clinician`.

1. Ask: "How many patients were born before 1980?" (answer 7)
2. `ast project stop`, then `ast project start -b`
3. In the **same conversation**: "And how many of those are female?" (truth: 1)

| Backend | What the coordinator logged | Answer to the follow-up |
|---|---|---|
| **Postgres** | the earlier turn was loaded; the plan was "count patients born before 1980 who are female" | **1** (correct) |
| **SQLite** (control) | `0 earlier turn(s) loaded` | a refusal: it had no idea what "those" meant |

Same code, same question, same restart: the only difference is where the turn was stored.

## What this does not show

- **One conversation, one follow-up, one run per backend.** It shows the mechanism works, not how often.
- **Local only.** A deployed Postgres may differ in variables, role, backups and limits (unverified).
- The control answer is a model's reaction to missing context and it varied in wording; I only rely on the log line
  `0 earlier turn(s) loaded`, which is deterministic.
- Only the last 3 turns are loaded (`load(last=3)`). There is no summarisation of long conversations.
- `ast project stop` keeps the volume, so conversation text stays on the machine. With real data, decide retention
  first: `purge(days)` exists but nothing calls it automatically.
- The SQLite path was unit-tested (ordering, user isolation, `forget`, `purge`); the Postgres path was tested only
  through the live chat above, not with a separate automated test.
