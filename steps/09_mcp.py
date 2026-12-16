"""Step 9: MCP, three ways, from raw to convenient.

Run from the repo root:   uv run python steps/09_mcp.py
Needs: Ollama + HAPI FHIR running (steps 1-4), the RAG index (step 5), `uv add mcp`.

  Part 1  The protocol by hand. No SDK: a subprocess and three JSON messages. This is all MCP is.
  Part 2  The SDK client (mcp.Client): the same conversation, with the plumbing done for you.
  Part 3  The agent from step 7, with its tools coming from the MCP server instead of a Python list.
"""

import asyncio
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from mcp import Client, StdioServerParameters  # noqa: E402

from core import agent  # noqa: E402
from core.mcp_toolbox import McpToolbox  # noqa: E402


def short(obj, n=230) -> str:
    return json.dumps(obj)[:n] + (" ..." if len(json.dumps(obj)) > n else "")


def part1_by_hand() -> None:
    print("=" * 78 + "\nPART 1: the protocol by hand (JSON-RPC, one JSON object per line)\n" + "=" * 78)
    # An MCP server over stdio is just a program that reads JSON lines on stdin and answers on stdout.
    server = subprocess.Popen(
        [sys.executable, "-m", "core.mcp_server", "--tools", "v1"], cwd=ROOT,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1,
    )

    def send(msg: dict) -> None:
        print(f"\nCLIENT -> {short(msg)}")
        server.stdin.write(json.dumps(msg) + "\n")
        server.stdin.flush()

    def receive() -> dict:
        reply = json.loads(server.stdout.readline())
        print(f"SERVER -> {short(reply)}")
        return reply

    # 1. Handshake: agree on a protocol version and say who we are.
    send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "by-hand", "version": "0"}}})
    receive()
    send({"jsonrpc": "2.0", "method": "notifications/initialized"})  # a notification: no id, no reply

    # 2. Discovery: "what can you do?" The answer carries each tool's name, description and JSON schema,
    #    exactly what we used to hard-code in core/tools.py and send to the model.
    send({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    receive()

    # 3. Use: "run this tool with these arguments". The result is a list of content blocks (here, text).
    send({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
        "name": "fhir_search", "arguments": {"resource_type": "Patient", "query": "_count=1"}}})
    receive()

    server.stdin.close()
    server.wait(timeout=10)


async def part2_sdk() -> None:
    print("\n" + "=" * 78 + "\nPART 2: the same thing with the SDK client\n" + "=" * 78)
    params = StdioServerParameters(command=sys.executable, args=["-m", "core.mcp_server", "--tools", "v1"], cwd=str(ROOT))
    async with Client(params) as client:  # starts the process, does the handshake
        listed = await client.list_tools()
        print("tools:", [t.name for t in listed.tools])
        result = await client.call_tool("fhir_search", {"resource_type": "Patient", "query": "_count=1"})
        print("result:", result.content[0].text[:140], "...")
        # The server validates arguments against the schema BEFORE our code runs:
        bad = await client.call_tool("fhir_search", {"resource_type": "Practitioner", "query": ""})
        print("outside the allowlist ->", bad.content[0].text[:130].replace("\n", " "), "...")


def part3_agent() -> None:
    print("\n" + "=" * 78 + "\nPART 3: the agent, with tools discovered over MCP\n" + "=" * 78)
    with McpToolbox("v1") as box:  # starts the server once and lists its tools
        print("the model will be offered:", [s["function"]["name"] for s in box.schemas])
        r = agent.run("How many patients are in the FHIR server?", toolbox=box)
        print(f"\n[{r.status}] {r.answer}")


if __name__ == "__main__":
    part1_by_hand()
    asyncio.run(part2_sdk())
    part3_agent()
