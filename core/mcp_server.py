"""An MCP server that exposes our tools (search_spec, fhir_search, and with v2 fhir_read, lookup_code).

MCP (Model Context Protocol) is a standard way for an agent to ask a server "what tools do you have?" and
"please run this one". Until now our tools were a Python dict inside the agent. Here the same functions
live in their own process and the agent talks to them over MCP:

    agent (client)  <-- JSON-RPC over stdin/stdout -->  this file (server)  -->  core/tools.py  -->  FHIR / Chroma

Nothing about the tools changes. Every call still goes through `tools.run_tool`, so the allowlist, the
read-only rule, the size caps and "errors come back as text" apply exactly as before. What changes is only
the plumbing, which lets any MCP client (our agent, Claude Code, Postman, a Fern-generated client...) use them.

Descriptions and parameter docs are copied from the schemas in core/tools.py, so there is one source of truth
and the model sees the same words whether it gets its tools locally or through MCP.

Run it on its own (it waits for a client on stdin, so you normally let the client start it):
    uv run python -m core.mcp_server --tools v1
IMPORTANT: stdout is the protocol channel. Never `print()` in this process; anything printed would corrupt it.
"""

import argparse
from typing import Annotated, Literal

from mcp.server.mcpserver import MCPServer
from pydantic import Field

from core import tools


def build(toolset: str = "v1") -> MCPServer:
    registry, schemas = tools.TOOLSETS[toolset]
    by_name = {s["function"]["name"]: s["function"] for s in schemas}

    def doc(tool: str, param: str) -> str | None:
        return by_name[tool]["parameters"]["properties"][param].get("description")

    Resource = Literal[tuple(tools.ALLOWED_RESOURCES)]  # the model may only pick from this closed list

    server = MCPServer(
        "regulated-agent-lab-fhir",
        instructions="Read-only tools over a local FHIR server with synthetic patients and a RAG index of the FHIR spec.",
    )

    # Each function below is a thin wrapper: MCP builds the tool's JSON schema from the type hints, and the
    # real work stays in core.tools. `description=` is passed explicitly so it matches core/tools.py word for word.

    @server.tool(name="search_spec", description=by_name["search_spec"]["description"])
    def search_spec(query: Annotated[str, Field(description=doc("search_spec", "query"))]) -> str:
        return tools.run_tool("search_spec", {"query": query}, registry)

    @server.tool(name="fhir_search", description=by_name["fhir_search"]["description"])
    def fhir_search(
        resource_type: Resource,
        query: Annotated[str, Field(description=doc("fhir_search", "query"))] = "",
    ) -> str:
        return tools.run_tool("fhir_search", {"resource_type": resource_type, "query": query}, registry)

    if "fhir_read" in by_name:  # only in the v2 toolset

        @server.tool(name="fhir_read", description=by_name["fhir_read"]["description"])
        def fhir_read(
            resource_type: Resource,
            id: Annotated[str, Field(description=doc("fhir_read", "id"))],
        ) -> str:
            return tools.run_tool("fhir_read", {"resource_type": resource_type, "id": id}, registry)

        @server.tool(name="lookup_code", description=by_name["lookup_code"]["description"])
        def lookup_code(
            term: Annotated[str, Field(description=doc("lookup_code", "term"))],
            resource_type: Annotated[
                Literal[tuple(sorted(tools._CODEABLE))], Field(description=doc("lookup_code", "resource_type"))
            ] = "Observation",
        ) -> str:
            return tools.run_tool("lookup_code", {"term": term, "resource_type": resource_type}, registry)

    return server


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--tools", default="v1", choices=sorted(tools.TOOLSETS))
    build(ap.parse_args().tools).run(transport="stdio")
