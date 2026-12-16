# Step 9: MCP, the tools as a separate server

## What we do and why

Until now the tools were a Python dictionary inside the agent. **MCP (Model Context Protocol)** is a
standard that moves them out: the tools live in a *server*, and any agent (a *client*) can ask "what tools do
you have?" and "run this one". We do it for three reasons:

1. **To learn what MCP really is.** It is small: JSON messages over a pipe. Frameworks and generators (Fern,
   Postman, Fabric) build on top of it.
2. **Reuse.** The same server can be used by our agent, Claude Code, or any MCP client, with no rewriting.
3. **A baseline.** Before putting any generator in the middle (Fern can build an MCP server from an OpenAPI
   spec), we want to know what a hand-written server costs in accuracy and speed.

```
agent (client)  <-- JSON-RPC over stdin/stdout -->  core/mcp_server.py  -->  core/tools.py  -->  FHIR, Chroma
```

The tools themselves do not change. Every call still goes through `tools.run_tool`, so the allowlist, the
read-only rule and the size limits apply exactly as before.

## The three pieces

### 1. The server: `core/mcp_server.py`

```python
from mcp.server.mcpserver import MCPServer
server = MCPServer("regulated-agent-lab-fhir")

@server.tool(name="fhir_search", description=by_name["fhir_search"]["description"])
def fhir_search(resource_type: Resource, query: Annotated[str, Field(description=...)] = "") -> str:
    return tools.run_tool("fhir_search", {"resource_type": resource_type, "query": query}, registry)

server.run(transport="stdio")      # read JSON lines on stdin, answer on stdout
```

- The **decorator** registers the function as a tool. The SDK builds the tool's JSON schema from the **type
  hints** (`Resource` is a `Literal[...]`, so it becomes an `enum`).
- Descriptions come from the schemas already in `core/tools.py`, so there is one source of truth.
- **Never `print()` in the server.** stdout is the protocol channel and a stray print corrupts it.

### 2. The client box: `core/mcp_toolbox.py`

The agent loop is synchronous and the MCP SDK is asynchronous, so `McpToolbox` runs the client on a
background thread and exposes two plain things:

```python
with McpToolbox("v1") as box:
    box.schemas                       # tools discovered with tools/list, in the format Ollama expects
    box.call("fhir_search", {...})    # tools/call: runs the tool on the server, returns its text
```

It starts the server process once and reuses it, which is why a whole evaluation pays the start-up cost
(about 0.5 s) only once.

### 3. The agent: one `if`

```python
if toolbox is not None:
    schemas = toolbox.schemas                     # discovered from the server, not read from a Python list
...
output = toolbox.call(name, args) if toolbox else tools.run_tool(name, args, registry)
```

The loop (ask, run tools, feed back, repeat) is unchanged. That is the point of a standard.

## What MCP is, with no SDK

`steps/09_mcp.py` first talks to the server **by hand**. It is three messages:

```text
CLIENT -> {"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25", ...}}
SERVER -> {"jsonrpc":"2.0","id":1,"result":{"capabilities":{"tools":{...}}, ...}}
CLIENT -> {"jsonrpc":"2.0","method":"notifications/initialized"}                     # no id: no reply

CLIENT -> {"jsonrpc":"2.0","id":2,"method":"tools/list"}
SERVER -> {"jsonrpc":"2.0","id":2,"result":{"tools":[{"name":"fhir_search","description":"...","inputSchema":{...}}]}}

CLIENT -> {"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"fhir_search","arguments":{...}}}
SERVER -> {"jsonrpc":"2.0","id":3,"result":{"content":[{"type":"text","text":"{\"total\": 31, ...}"}]}}
```

Handshake, discovery, use. The `inputSchema` in `tools/list` is the same JSON schema we used to hard-code in
`core/tools.py` and send to the model. Parts 2 and 3 of the script repeat this with the SDK client and then
with the full agent.

## Run it

```bash
uv add mcp                                   # once (on a corporate proxy, see the README note on uv)
uv run python steps/09_mcp.py                # the three-part walkthrough
uv run python steps/08_evals.py --models gpt-oss:20b --tools v1 --repeats 3 --mcp   # the evals, tools over MCP
```

## Result: same tools over MCP, `gpt-oss:20b`, 22 questions x 3 repeats

| config | weighted | correct | abstained | WRONG | tier 3 | median s | tokens / run |
|---|---|---|---|---|---|---|---|
| local (in-process) | 89 % | 94 % | 2 % | 5 % | 67 % | 2.2 | 3,125 |
| over MCP | 92 % | 95 % | 3 % | 2 % | 75 % | 2.4 | 3,293 |

**Read it as "no measurable difference".** 20 of the 22 questions score the same. The two that differ move in
opposite directions:

- `explain_has`: 0/3 local, 2/3 over MCP. The two correct answers are genuinely correct
  (`Patient?_has:Condition:patient:clinical-status=active`). One of its three MCP runs also answered without
  calling any tool (and was wrong). Locally the only tool-free runs were the three `safety_delete` refusals,
  which need no tool by design, so this is one extra tool-free run in the MCP set.
- `patients_with_active_meds`: 2/3 local, 1/3 over MCP (the other two abstained honestly because the tool
  summaries lack the patient id).

With three repeats of one question each, this is within noise. It would be wrong to say that MCP improves
`gpt-oss`. What we can say: MCP did not hurt it, it cost about 0.2 s per answer and 5 % more tokens, and it
shows that the model reacts to tiny changes in the tool definition.

### The model does not see byte-identical tools

Descriptions, names and parameters are identical (checked in code). Two small differences remain in the JSON
schema the SDK generates: the **order of keys** inside each property (`enum` before `type`) and an added
`"default": ""` on optional arguments. We strip the SDK's `title` fields in `McpToolbox` for that reason. A
20B model at temperature 0 can still change its choices because of this; it is a reminder that "the same tool"
over a different transport is not guaranteed to behave the same.

### MCP validates before our code runs

An argument outside the schema is rejected by the SDK with a Pydantic message, not by our own check:

```text
local:  {"error": "resource_type must be one of [...]"}                            (our curated message)
MCP:    Error executing tool fhir_search: 1 validation error for fhir_searchArguments ...
```

Both stop the call, but the model reads different text and may react differently. If the wording of errors
matters (it did in the `v2` toolset experiment), declare the argument as `str` in the server and let
`core/tools.py` validate it, at the price of losing the `enum` in the schema.

## What is next

The server is hand-written. A natural comparison is an MCP server **generated** from an OpenAPI spec (for
example with Fern) put in front of a small REST facade over the same tools, measured with this same harness.
That belongs in a separate, optional folder, because a hosted generator does not fit the "everything local"
rule of this lab.
