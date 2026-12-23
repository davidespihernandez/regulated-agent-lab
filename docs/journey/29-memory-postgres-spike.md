# Step 29 (spike): can the coordinator keep its memory in Astro's Postgres?

The coordinator's conversation memory is a SQLite file inside its container (`core/bus/memory.py`), so it is lost
when the container is recreated. Step 24 noted that Astro injects `POSTGRES_*` only into the **agent**, and here
the agent is the coordinator, the one process that owns the memory. This spike checks that this is enough.

## What I did

Added one entry to `knowledge` in `astro/david-espi-fhir-bus/astropods.yml`:

```yaml
knowledge:
  busmemory:
    provider: postgres
```

(The key is unique to this project: local volumes are named `knowledge-<key>-data` and are not namespaced per
project.) Added `psycopg[binary]` to the agent's requirements, started the project, and from inside the
coordinator container connected, wrote a row and read it back. No secret was printed.

## What I found (local only)

| Question | Answer |
|---|---|
| Does the coordinator get Postgres variables? | **Yes**: `POSTGRES_HOST`, `_PORT`, `_DB`, `_USER`, `_PASSWORD`. Five separate variables, not a connection URL, so the code builds the connection from them. |
| Can it connect and write? | **Yes.** PostgreSQL 17.11; the role is a superuser. |
| Survives an agent container restart? | **Yes** (1 row before, 1 after `docker restart` of the agent only). |
| Survives `ast project stop` and `start`? | **Yes**: the volume `knowledge-busmemory-data` stays and the row was still there. |
| Do the specialists get it too? | No, as in step 24: only the agent receives `POSTGRES_*`. That is what we want, because only the coordinator should hold the conversation. |

## What this does not show

- **Local only.** I did not deploy anything. Whether the deployed Postgres gives the same variables, the same
  role, a backup story or limits is unverified.
- The probe wrote one row. Nothing here tests concurrency, large histories or a schema change.
- The volume is **not removed by `ast project stop`**, so conversation text (which can contain patient data)
  stays on the machine until the volume is deleted. With synthetic data it does not matter; with real data
  retention and deletion would have to be decided.
- Memory in the coordinator still uses SQLite; this step only proves the Postgres path is open.

## A correction found on the way

I had written in several documents that `ast project start -b` *rebuilds*. `-b` is `--background` (start and
return). Without it the command stays attached to the logs and does not return, which is why one of my commands
in this step hung until I stopped it. `--rebuild` is the flag that forces a fresh build.
