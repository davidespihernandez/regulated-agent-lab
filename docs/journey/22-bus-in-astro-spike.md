# Step 22: can the bus live inside one Astro blueprint? (a spike)

Step 21 left the multi-agent bus running as plain Python processes next to Docker. The goal is to run it under
Astro, locally first. This step is only about **feasibility**: no model, no FHIR, nothing from the real lab.

## Question 1: can one blueprint hold several agents?

**No, not in CLI 0.40.** I read the public schema (`https://astropods.com/schema/package.json`, the one the
scaffolded `astropods.yml` points to). `agent` is a single object ("Main agent container") and the top level
does not accept other keys, so a blueprint has exactly one agent.

Two things worth knowing, both only read and not tried:
- The schema mentions an **agent mesh**: `agent.jobs` are "jobs the agent takes tasks for on the agent mesh,
  advertised only when the agent is deployed with the mesh interface". But `agent.interfaces` only accepts
  `frontend` and `messaging` in this version, and `ast docs` does not mention the mesh. Version 0.41 is
  available; I did not upgrade to see whether it adds it.
- Several local agents can run at the same time (`ast project list` shows each one). Whether one can reach
  another was not tested; each project gets its own Docker network (`<name>-network`).

## Question 2: can the other pieces be containers of the same blueprint?

The mechanism step 10 used for HAPI FHIR is a **custom container under `knowledge`**. The spike
(`astro/david-espi-bus-spike`) uses it twice:

| Piece | How it is declared | Result |
|---|---|---|
| Redpanda (the broker) | `knowledge.spikebus.container.build`: a 2-line Dockerfile, because a custom container cannot pass a command | Starts and stays up |
| A worker that never exits | `knowledge.spikeworker.container.build`, no port | Starts and stays up, waits for the broker, then consumes |
| The user-facing agent | `agent`, as in step 10 | Starts; sees the broker |

What was checked, first from inside the agent container and then through the real chat:
- The agent receives `KNOWLEDGE_SPIKEBUS_HOST=knowledge-spikebus` and `KNOWLEDGE_SPIKEBUS_PORT=9092`.
- Containers reach each other by the name **`knowledge-<key>`** (Docker alias on the project's network).
- Three messages went agent -> broker -> worker -> broker -> agent from inside the container, and two more went
  through the real path: `ast chat` -> messaging sidecar -> agent -> Redpanda -> worker -> Redpanda -> agent ->
  `ast chat`. Each reply carried the right id and the worker log shows every task. Round trips took 2-3 ms (a
  number about a tiny local test, not about the real lab).

## Gotchas found on the way

1. **`environment` under a custom container is accepted by the schema and silently ignored locally.** The worker
   started without its variable and crashed. The documented way is `inputs` with a `default`; it worked.
2. **Only the agent gets the `KNOWLEDGE_*` variables.** The worker received none, so it needs the broker address
   through an input (here `knowledge-spikebus:9092`).
3. **No restart policy locally** (`restart=no`): a worker that exits stays down. It must retry on its own until
   the broker is ready, which the spike does. What happens on a deployed agent was not checked.
4. **A custom container's port is published on the host** (`0.0.0.0:9092`). That is an unauthenticated broker
   reachable from the network the laptop is on. Stop the project when you are not using it.
5. **Without a `dev` block the messaging sidecar does not start locally.** The first run brought up the three
   containers but no `astro-messaging`; the agent logged "Waiting for messaging service" ten times and `ast chat`
   answered "no local chat is running". My first guess was the expired `ast` login. **That was wrong**: after
   logging in again the result was identical. The difference was in `astropods.yml`: the step 10 project has
   `dev.interfaces.messaging.adapters: [web]` and the spike did not. With that block added, `astro-messaging`
   starts and `ast chat` works. The docs I read do not say this; I found it by diffing the two files.

## What this suggests for the real bus (hypothesis, not built)

| Option | Idea | Status |
|---|---|---|
| A | Everything in one agent container: coordinator and specialists as tasks, Redpanda as a container | Works by construction; loses the separate processes that justified the bus |
| B | The coordinator is the `agent`; `data` and `policy` are custom containers built from this repo's `core/`; Redpanda is a custom container | The mechanics above work. Unknown: how the platform treats long-running workers declared as knowledge, on deploy |
| C | Three blueprints | Each in its own network; not tested |

B keeps the point of the bus (separate processes, separate permissions, an audit topic) and fits Astro's model
only by using `knowledge` for something that is not knowledge. That is a stretch worth saying out loud.

The role also has a natural source in Astro: the chat adapter hands the agent a `user_id` per message. A map from
user to role in the coordinator would replace the parameter that step 19 left as a weak spot. Not tried.

## Not verified

- Behaviour on a deployed agent: restarts, billing of the extra containers, resource limits, where the data lives.
- Anything with a model, FHIR or the real specialists.
