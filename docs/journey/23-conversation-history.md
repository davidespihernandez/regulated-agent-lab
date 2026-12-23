# Step 23: conversation memory in Astro, and what `supports_history` does

Until now `ast chat "..." --conversation <id>` printed an id and the agent ignored it. This step makes the agent
remember within a conversation and records what Astro does and does not do for us.

## Who stores what

| Piece | What it holds | Where |
|---|---|---|
| Astro's messaging sidecar | The whole chat, as the user sees it | A SQLite file, `/data/chat.db`, in the Docker volume `<project>-agent-data`. The volume **survives `ast project stop`** |
| The agent | Whatever it chooses to keep | Nothing, until this step |
| The model | Nothing. It only sees the messages we send in each request | |

**The agent receives only the current message** plus `options.conversation_id` and `options.user_id`. Before this
step, a follow-up in the same conversation was answered as if it were the first message.

## What `supports_history` is (from the adapter library's source, `astropods_adapter_core`)

If `get_config()` returns `"supports_history": True`, the platform may fill `options.history`: the earlier turns
(`user` and `assistant` texts, oldest first, and `is_complete`, false when older turns were left out for size). The
library documents it as set **"when the earlier turns differ from what the agent last answered"**, and says to
*replace what you store for that conversation* with them. So it is a **resynchronisation**, not a feed sent with
every message. The agent is expected to keep its own memory per conversation and use `history` to repair it.

## What was built

| File | Change |
|---|---|
| `core/agent.py` | `run(..., history=None)`: earlier turns go between the system prompt and the new question. With `None` nothing changes, so no earlier result is affected |
| `astro/david-espi-fhir-agent/agent/main.py` | A `MEMORY` dict keyed by `conversation_id`. Each answer is appended. If Astro sends `history`, it replaces what we hold. At most the last 6 turns are used, each cut to 1500 characters |
| same | `get_config()` declares `supports_history: True`. A log line per message says whether Astro sent history |

Only the final texts are kept, not the tool calls that produced them, so a follow-up cannot reuse a tool result.

## Results (local, `gpt-oss:20b`)

| Test | Reply |
|---|---|
| Turn 1: "my favourite resource type is Observation" | acknowledged |
| Turn 2, same conversation: "what is my favourite resource type?" | "Observation" |
| Turn 3, same conversation: "using that resource type, how many are on the server?" | it queried `Observation` |
| Same question in a **new** conversation | `I DON'T KNOW` (no leakage between conversations) |
| Before this step, turn 2 in the same conversation | `I DON'T KNOW` |
| **After restarting the agent container**, same conversation | `I DON'T KNOW` |

Astro sent `history` in **0 of 5 messages**, including the one right after the restart.

## What this tells us

1. **The memory the agent keeps is in the process.** Restart the container and it is gone, and Astro does not
   repair it: from the platform's point of view the conversation had not drifted. For anything real, the agent needs a
   persistent store keyed by conversation. The Postgres sidecar the lab already has would do.
2. **`history` is not a substitute for that store.** It arrives on divergence, not on loss. Treat it as a repair
   channel.
3. **For the bus (steps 14-22):** the coordinator's own SQLite memory cannot just be replaced by "ask Astro for
   the history". The coordinator still needs its own persistent memory, keyed by `conversation_id`.

## Not verified

- **When Astro does send `history`.** I did not exercise the case the library describes (editing an earlier message or
  branching the conversation in the chat UI). So I cannot say what the `supports_history` flag changes in practice; I
  only know what the source says.
- Behaviour on a **deployed** agent, and whether `is_complete=false` ever occurs.
- `options.get_thread_history`, which the library offers for platform threads such as Slack. Not read in detail.

## Caveats for real use

- **Privacy:** the chat store persists between runs, and anything a user types lands in it. With patient data you
  would have to decide retention. Locally you can delete it with `docker volume rm <project>-agent-data` (project
  stopped); that also deletes the older conversations.
- **Scope:** the memory is keyed by `conversation_id` only. `options.user_id` is also available, and a real system
  should scope memory to the pair so one user cannot continue another's conversation.
- The conversation text may be quoted back to the model on every turn, so it counts against the context window
  (hence the 6 turns and 1500 characters).

## Try it

```bash
docker stop hapi-fhir          # the project brings its own HAPI on port 8080
cd astro/david-espi-fhir-agent
ast project start -b
ast chat "Remember: my favourite resource type is Observation. Do not search."   # prints a conversation id
ast chat "What is my favourite resource type?" --conversation <that id>
ast chat "What is my favourite resource type?"                                   # new conversation: it does not know
docker logs david-espi-fhir-agent-agent-1 | grep astro_sent_history              # did Astro send history?
ast project stop
```
