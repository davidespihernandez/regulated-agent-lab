# Step 6: Tools

Goal: let the model *ask* for things (search the spec, query the FHIR server) while our code decides
what actually runs.

Code: [`core/tools.py`](../../core/tools.py) and [`steps/06_tools.py`](../../steps/06_tools.py).

```bash
uv run python steps/06_tools.py
```

## What a tool is

A tool is two things:

1. A **description** sent with every request: name, what it does, and a JSON Schema for its
   arguments. This is a prompt like any other.
2. A normal **Python function** that *we* run.

The model never executes anything. When it wants a tool it answers with structured text instead of
prose:

```json
{"function": {"name": "fhir_search",
              "arguments": {"resource_type": "Observation", "query": "patient=1421&_count=3"}}}
```

Our code reads it, runs the function, and sends the output back as a message with `role: "tool"`.
The model then continues with that information. This works because the model was trained to emit
this format reliably (not every model is; check for the "tools" tag in the Ollama library).

```
user question ──► model ──► tool_calls ──► OUR CODE runs the function ──► tool message ──► model ──► answer
```

## The two tools

| Tool | What it does | Source |
|---|---|---|
| `search_spec(query)` | Returns the FHIR spec chunks closest in meaning to the query | The RAG from step 5 |
| `fhir_search(resource_type, query)` | Runs a FHIR search and returns a compact summary | The live server from step 4 |

Design decisions worth copying:

- **Read-only by construction.** `fhir_search` can only call `fhir.search`, which performs GET. There
  is no write tool and no code path to one. A prompt cannot talk the model into something that does
  not exist. (A system prompt saying "never write" is a request; the absence of a function is a
  guarantee.)
- **Allowlist, not blocklist.** Only six resource types can be queried; `Patient/../metadata` and
  `AuditEvent` are refused. Parameter names are validated, `_include` is refused, and the page size
  is capped at 20.
- **Compact output.** A raw FHIR `Observation` is hundreds of tokens. We return `id, date, name,
  value`. The model reads tokens, so smaller results mean faster and more accurate answers. The
  output is also capped at 6,000 characters to protect the context window.
- **Errors are text, not crashes.** A bad argument, an HTTP 400 from the server or an unreachable
  service all come back as `{"error": "..."}`. The model can read it and try again. (Our first
  version let a connection error escape as a Python exception, contradicting its own docstring; we
  found it when the FHIR container had stopped. Always test the failure paths.)
- **A `query` string instead of a nested object.** Small models handle
  `"patient=1421&_sort=-date"` (the URL they see in the spec) better than a nested JSON object of
  parameters.

## What we observed

**The tools work.** "How many patients are in the FHIR server?" → the model calls
`fhir_search(Patient)`, receives `total: 31`, and answers "31 patients". It used the `total` field,
not the 10 patients on the first page.

**Safety rules hold** (part C of the script): unknown resource types, path tricks, odd parameter
names, `_include`, a 100,000-item page (capped to 20) and an unknown tool are all refused or limited
without crashing.

**A leak that fooled us.** Our first tool description used the example
`patient=1421&_sort=-date&_count=3`. The model answered "newest observations of patient 1421"
perfectly, and we almost wrote that down as a success. It had copied the example. With a neutral
example (`patient=<id>&_count=5`) the model wrote `_sort=date:desc` three times out of three: the
same wrong syntax it produced in step 5. Lessons:

1. **Tool descriptions are prompts, and examples are the strongest part of a prompt.** Never put the
   answer to your test questions in them. This matters most for the evals in step 8.
2. **The model's FHIR knowledge is shaky** even for a simple, common query.

**The server is the safety net.** HAPI answers the wrong query with a precise error:

```
HTTP 400: Unknown _sort parameter value "desc" for resource type "Observation" ...
```

Our tool hands that error to the model as text. The model's next move (unprompted) was to call
`search_spec("sort search results")`: a short, focused query, exactly the kind that worked in step 5.
That is self-correction. Our script stops after one round of tool calls, so its final answer is empty
at this point. Repeating "ask, run, return the result" until the model has an answer is the agent
loop.

## Takeaways

- The model proposes, the program disposes: safety belongs in the code that runs the tool.
- Return little, return structured, return errors as text.
- A live system that validates requests (HAPI) is a better teacher than documentation alone.
- Next: the loop (step 7).
