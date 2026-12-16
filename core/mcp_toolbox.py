"""The agent's side of MCP: start a server, ask it for its tools, call them.

The agent loop (core/agent.py) is plain synchronous Python, but the MCP SDK is asynchronous. Instead of
rewriting the agent, `McpToolbox` hides the async part: it runs the MCP client on a background thread with its
own event loop and offers two plain methods:

    with McpToolbox("v1") as box:
        box.schemas                          # the tools, in the format Ollama expects
        box.call("fhir_search", {...})       # run one tool, get its text result back

That is the same shape the agent already used for local tools (a list of schemas and a function that runs
a tool), so the loop barely changes. The server process is started once and reused for many questions.
"""

import asyncio
import sys
import threading
from pathlib import Path

from mcp import Client, StdioServerParameters

REPO_ROOT = Path(__file__).resolve().parent.parent


def _strip_titles(schema):
    """The SDK adds a "title" to every property (derived from the argument name). Our local schemas have none,
    and we want the model to see exactly the same words either way, so drop them."""
    if isinstance(schema, dict):
        return {k: _strip_titles(v) for k, v in schema.items() if k != "title"}
    if isinstance(schema, list):
        return [_strip_titles(v) for v in schema]
    return schema


class McpToolbox:
    def __init__(self, toolset: str = "v1"):
        self.toolset = toolset
        self.schemas: list[dict] = []
        self._loop = asyncio.new_event_loop()
        self._ready = threading.Event()
        self._stop: asyncio.Event | None = None
        self._client: Client | None = None
        self._error: BaseException | None = None
        self._thread = threading.Thread(target=self._run, daemon=True)

    # ---- background thread: owns the connection for its whole life ---------------------------------------
    def _run(self) -> None:
        self._loop.run_until_complete(self._main())

    async def _main(self) -> None:
        params = StdioServerParameters(  # "launch this command and talk to it over stdin/stdout"
            command=sys.executable, args=["-m", "core.mcp_server", "--tools", self.toolset], cwd=str(REPO_ROOT)
        )
        self._stop = asyncio.Event()
        try:
            async with Client(params) as client:
                self._client = client
                listed = await client.list_tools()  # "what tools do you have?"
                self.schemas = [
                    {"type": "function", "function": {
                        "name": t.name,
                        "description": t.description or "",
                        "parameters": _strip_titles(t.input_schema),
                    }}
                    for t in listed.tools
                ]
                self._ready.set()
                await self._stop.wait()  # keep the connection open until close() is called
        except BaseException as e:  # noqa: BLE001 - report start-up failures to the caller instead of hanging
            self._error = e
            self._ready.set()

    # ---- public, synchronous API --------------------------------------------------------------------------
    def __enter__(self) -> "McpToolbox":
        self._thread.start()
        self._ready.wait(timeout=60)
        if self._error or not self.schemas:
            raise RuntimeError(f"could not start the MCP server: {self._error!r}")
        return self

    def call(self, name: str, arguments: dict) -> str:
        """Run one tool on the server and return its text. Errors come back as text, like local tools."""
        async def _call() -> str:
            result = await self._client.call_tool(name, arguments)
            text = "".join(c.text for c in result.content if getattr(c, "text", None))
            return text if not result.is_error else '{"error": %s}' % __import__("json").dumps(text)
        return asyncio.run_coroutine_threadsafe(_call(), self._loop).result(timeout=120)

    def __exit__(self, *exc) -> None:
        if self._stop is not None:
            self._loop.call_soon_threadsafe(self._stop.set)
        self._thread.join(timeout=10)
