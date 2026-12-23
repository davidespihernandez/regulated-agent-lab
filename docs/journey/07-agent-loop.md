# Step 7: The agent loop

## What we do and why

In step 6 the model could *ask* for a tool, but we ran one round trip and stopped. An **agent** is
just that round trip repeated until the model has an answer. There is no special "agent model":
it is an ordinary chat model inside a loop that our code controls.

```python
for _ in range(max_steps):
    reply = llm.chat(messages, tools=tools.SCHEMAS)      # 1. the model proposes
    messages.append(reply["message"])                    #    (its turn goes into the history)
    calls = reply["message"].get("tool_calls")
    if not calls:                                        # 2. no tool requested -> final answer
        return reply["message"]["content"]
    for call in calls:                                   # 3. otherwise WE run each tool
        output = tools.run_tool(call["function"]["name"], call["function"]["arguments"])
        messages.append({"role": "tool", "content": output})   # 4. the model reads it next turn
```

The model never executes anything. It only produces text; the loop decides what runs. That is
why the allowlist and read-only rules from step 6 still protect us.

## Safeguards (each is a few lines in `core/agent.py`)

| Safeguard | Why it exists |
|---|---|
| `max_steps` (8) | A confused model would otherwise loop forever and burn tokens. |
| Repeated-failure guard | Re-sending a call that already failed means the model is not learning from the error. |
| **Abstention** | In a healthcare setting a wrong answer is worse than none, so the agent says `I DON'T KNOW: <reason>`. When steps run out we do **not** return the model's half-finished text. |
| Trace (`Result.steps`) | Every tool call, its arguments and its result are recorded, so a run can be audited. |

The system prompt carries the policy ("never rely on memory", "if you cannot verify, reply
`I DON'T KNOW`"), but the *loop* enforces the hard limits. A prompt is a request; code is a guarantee.

## Run it

```bash
uv run python steps/07_agent.py
```

Needs Ollama (`qwen3:8b`, `nomic-embed-text`), the HAPI server loaded (step 4) and the index (step 5).

## What happened (qwen3:8b, temperature 0)

| Question | Outcome |
|---|---|
| How many patients? | `fhir_search(Patient)` -> "31". 2 model calls, ~5 s. |
| 3 most recent observations of a patient | **Abstained.** The model wrote `_sort=date:desc` (wrong; the correct form is `_sort=-date`). HAPI returned an error, the model searched the spec, and the retrieved chunk even says *"optionally with a '-' prefix"*, yet it re-sent `date:desc`. |
| Home address of patient 999999 | Tried a bad query, fixed it, found no such patient, abstained. |

## Lessons

1. **Retrieval worked; the model did not apply it.** The chunk with the answer was returned, so
   the failure is in using the text, not in finding it. This is exactly what step 8 will measure
   separately: *did we retrieve the right chunk?* versus *did the model use it?* A bigger model may
   behave differently, and we will find out by comparison rather than by guessing.
2. **Our first guard was too weak.** It only caught identical calls made *back to back*. The model
   interleaved spec searches, so the same failing call came back three times before the step cap.
   We now remember every call that failed. Guards need testing against real failures.
3. **Abstaining is a feature.** An honest "I don't know" with the full trace is more useful than a
   confident wrong query, and it is something we can score in evals.
4. **Run-to-run variance is real.** Even at temperature 0 the exact path can change between runs,
   so one successful run proves little. Step 8 repeats each question.
