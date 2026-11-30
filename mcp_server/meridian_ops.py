import argparse
import json
import os
from pathlib import Path
from typing import Any
from mcp.server.mcpserver import MCPServer
from mcp.types import (
    GetPromptResult,
    Prompt,
    PromptArgument,
    PromptMessage,
    Resource,
    TextContent,
    Tool,
    ToolAnnotations,
)
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route
import uvicorn

from desk.tools import (
    BEDROCK_TOOL_CONFIG,
    calculate,
    check_stock,
    draft_email,
    execute_tool,
    get_order,
    search_catalog,
    search_orders,
    search_policies,
)

MCP_SPEC_VERSION = "2026-07-28"
POLICIES_DIR = Path("policies")

WRITE_TOOLS = {"draft_email"}
READ_TOOLS = {
    "get_order",
    "search_orders",
    "check_stock",
    "search_catalog",
    "calculate",
    "search_policies",
}


def _load_token_scopes() -> dict[str, set[str]]:
    read_tok = os.getenv("MCP_READ_TOKEN", "meridian-read-token")
    admin_tok = os.getenv("MCP_ADMIN_TOKEN", "meridian-admin-token")
    return {
        read_tok: {"read"},
        admin_tok: {"read", "write"},
    }


def _build_mcp_tools() -> list[Tool]:
    """Convert Meridian tool specs into official MCP Tool definitions with annotations."""
    mcp_tools: list[Tool] = []
    for item in BEDROCK_TOOL_CONFIG["tools"]:
        spec = item["toolSpec"]
        name = spec["name"]
        if name not in READ_TOOLS and name not in WRITE_TOOLS:
            continue
        is_write = name in WRITE_TOOLS
        mcp_tools.append(
            Tool(
                name=name,
                description=spec["description"],
                inputSchema=spec["inputSchema"]["json"],
                annotations=ToolAnnotations(
                    title=name.replace("_", " ").title(),
                    readOnlyHint=not is_write,
                    destructiveHint=is_write,
                    idempotentHint=not is_write,
                    openWorldHint=False,
                ),
            )
        )
    return mcp_tools


def _list_policy_resources() -> list[Resource]:
    resources: list[Resource] = []
    if not POLICIES_DIR.exists():
        return resources
    for md_file in sorted(POLICIES_DIR.glob("*.md")):
        resources.append(
            Resource(
                uri=f"policy://{md_file.name}",
                name=md_file.name,
                title=f"Meridian Policy: {md_file.stem.replace('_', ' ').title()}",
                description=f"Official Meridian Supply Co. policy document ({md_file.name})",
                mimeType="text/markdown",
            )
        )
    return resources


def _read_policy_resource(uri: str) -> str:
    prefix = "policy://"
    if not uri.startswith(prefix):
        raise ValueError(f"Unsupported resource URI '{uri}'. Expected 'policy://<filename>'.")
    filename = Path(uri[len(prefix):]).name
    target = POLICIES_DIR / filename
    if not target.exists():
        raise FileNotFoundError(f"Policy resource '{uri}' not found.")
    return target.read_text(encoding="utf-8")


def _list_prompts() -> list[Prompt]:
    return [
        Prompt(
            name="delay-apology",
            title="Delayed Order Investigation & Customer Apology",
            description=(
                "Investigate delayed orders for a customer, verify live warehouse stock and restock ETAs, "
                "cite relevant Meridian shipping/backorder policies, and draft an apology email to outbox/."
            ),
            arguments=[
                PromptArgument(
                    name="customer_name",
                    description="Customer company name (e.g. 'Apex Industries')",
                    required=True,
                ),
                PromptArgument(
                    name="order_id",
                    description="Optional specific order ID (e.g. 'MS-10388'). Leave blank to check all orders delayed > 5 days.",
                    required=False,
                ),
            ],
        )
    ]


def _get_prompt(name: str, arguments: dict[str, str] | None) -> GetPromptResult:
    if name != "delay-apology":
        raise ValueError(f"Unknown prompt '{name}'.")
    args = arguments or {}
    customer = args.get("customer_name", "Apex Industries")
    order_id = args.get("order_id", "").strip()

    if order_id:
        instruction = (
            f"Look up order {order_id} for {customer}, check warehouse stock and restock ETA for every item on that order, "
            f"search Meridian shipping/backorder policies for applicable terms, and draft a polite apology email "
            f"to the customer's purchasing team saved in outbox/ with inline policy citations."
        )
    else:
        instruction = (
            f"Find all orders for {customer} delayed more than 5 days, check whether the ordered items are back in stock "
            f"(including restock ETAs), search Meridian shipping/backorder policies for applicable clauses, and draft "
            f"an apology email saved to outbox/ quoting the relevant policy sections."
        )

    return GetPromptResult(
        description=f"Delay apology workflow for {customer}",
        messages=[
            PromptMessage(
                role="user",
                content=TextContent(type="text", text=instruction),
            )
        ],
    )


def create_stdio_mcp_server() -> MCPServer:
    """Create the MCP v2.3 MCPServer instance for stdio transport."""
    mcp = MCPServer(
        name="meridian-ops",
        instructions="Meridian Supply Co. operations MCP server (orders, stock, catalog, policies, outbox drafts).",
    )

    read_ann = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
    write_ann = ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False)

    @mcp.tool(name="get_order", description="Look up live status, tracking, delay days, and items for one order ID.", annotations=read_ann)
    def tool_get_order(order_id: str) -> dict[str, Any]:
        return get_order(order_id=order_id)

    @mcp.tool(name="search_orders", description="Search customer orders by customer_name, status, and/or min_days_delayed.", annotations=read_ann)
    def tool_search_orders(
        customer_name: str | None = None,
        status: str | None = None,
        min_days_delayed: int | None = None,
    ) -> dict[str, Any]:
        return search_orders(customer_name=customer_name, status=status, min_days_delayed=min_days_delayed)

    @mcp.tool(name="check_stock", description="Check warehouse inventory quantity and restock ETA for a product SKU.", annotations=read_ann)
    def tool_check_stock(sku: str) -> dict[str, Any]:
        return check_stock(sku=sku)

    @mcp.tool(name="search_catalog", description="Search the Meridian product catalog by keyword/SKU and optional filters.", annotations=read_ann)
    def tool_search_catalog(query: str, filters: dict[str, Any] | None = None) -> dict[str, Any]:
        return search_catalog(query=query, filters=filters)

    @mcp.tool(name="calculate", description="Evaluate an exact arithmetic expression deterministically.", annotations=read_ann)
    def tool_calculate(expression: str) -> dict[str, Any]:
        return calculate(expression=expression)

    @mcp.tool(name="search_policies", description="Search Meridian policy documents using Hybrid + Rerank retrieval.", annotations=read_ann)
    def tool_search_policies(query: str) -> dict[str, Any]:
        return search_policies(query=query)

    @mcp.tool(name="draft_email", description="Save a drafted email to outbox/ without sending externally.", annotations=write_ann)
    def tool_draft_email(to: str, subject: str, body: str) -> dict[str, Any]:
        return draft_email(to=to, subject=subject, body=body)

    # Register policy documents as MCP resources (policy://<filename>)
    for res in _list_policy_resources():
        uri_str = str(res.uri)

        def _make_reader(target_uri: str):
            def _reader() -> str:
                return _read_policy_resource(target_uri)
            return _reader

        mcp.resource(
            uri_str,
            name=res.name,
            title=res.title,
            description=res.description,
            mime_type="text/markdown",
        )(_make_reader(uri_str))

    @mcp.prompt(
        name="delay-apology",
        title="Delayed Order Investigation & Customer Apology",
        description="Investigate delayed orders for a customer, check stock, cite policies, and draft an apology email.",
    )
    def prompt_delay_apology(customer_name: str = "Apex Industries", order_id: str = "") -> str:
        res = _get_prompt("delay-apology", {"customer_name": customer_name, "order_id": order_id})
        return res.messages[0].content.text

    return mcp


# ---------------------------------------------------------------------------
# Stateless Streamable HTTP Transport (MCP Spec 2026-07-28) + Bearer Scope Auth
# ---------------------------------------------------------------------------

def _jsonrpc_ok(req_id: Any, result: dict[str, Any]) -> JSONResponse:
    return JSONResponse(
        content={"jsonrpc": "2.0", "id": req_id, "result": result},
        headers={"MCP-Protocol-Version": MCP_SPEC_VERSION},
    )


def _jsonrpc_err(req_id: Any, code: int, message: str, http_status: int = 200) -> JSONResponse:
    return JSONResponse(
        status_code=http_status,
        content={"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}},
        headers={"MCP-Protocol-Version": MCP_SPEC_VERSION},
    )


def create_http_app(instance_name: str = "meridian-ops-http") -> Starlette:
    """
    Stateless MCP Streamable HTTP endpoint (spec 2026-07-28):
    - No session handshake or Mcp-Session-Id required; every POST /mcp is self-contained.
    - Enforces Bearer token auth (401) and read/write per-tool scopes (403).
    """

    async def mcp_endpoint(request: Request) -> JSONResponse:
        origin = request.headers.get("origin")
        if origin and not (
            origin.startswith("http://localhost")
            or origin.startswith("http://127.0.0.1")
            or origin.startswith("https://localhost")
        ):
            return _jsonrpc_err(None, -32003, f"Forbidden Origin: {origin}", http_status=403)

        auth_header = request.headers.get("authorization", "")
        if not auth_header.startswith("Bearer "):
            return _jsonrpc_err(
                None,
                -32001,
                "Unauthorized: Missing or malformed 'Authorization: Bearer <token>' header.",
                http_status=401,
            )
        token = auth_header[len("Bearer "):].strip()
        token_scopes = _load_token_scopes()
        if token not in token_scopes:
            return _jsonrpc_err(None, -32001, "Unauthorized: Invalid Bearer token.", http_status=401)
        scopes = token_scopes[token]

        try:
            body = await request.json()
        except Exception:
            return _jsonrpc_err(None, -32700, "Parse error: Invalid JSON body.", http_status=400)

        req_id = body.get("id")
        method = body.get("method", "")
        params = body.get("params") or {}

        if method == "initialize":
            return _jsonrpc_ok(
                req_id,
                {
                    "protocolVersion": MCP_SPEC_VERSION,
                    "serverInfo": {"name": instance_name, "version": "1.0.0"},
                    "capabilities": {
                        "tools": {"listChanged": False},
                        "resources": {"subscribe": False, "listChanged": False},
                        "prompts": {"listChanged": False},
                    },
                },
            )

        if method in {"notifications/initialized", "ping"}:
            return _jsonrpc_ok(req_id, {"status": "ok", "instance": instance_name})

        if method == "tools/list":
            if "read" not in scopes:
                return _jsonrpc_err(req_id, -32003, "Forbidden: 'read' scope required.", http_status=403)
            tools_payload = [t.model_dump(exclude_none=True) for t in _build_mcp_tools()]
            return _jsonrpc_ok(req_id, {"tools": tools_payload})

        if method == "tools/call":
            tool_name = params.get("name", "")
            tool_args = params.get("arguments") or {}

            required_scope = "write" if tool_name in WRITE_TOOLS else "read"
            if required_scope not in scopes:
                return _jsonrpc_err(
                    req_id,
                    -32003,
                    f"Forbidden: Tool '{tool_name}' requires '{required_scope}' scope (token has {sorted(scopes)}).",
                    http_status=403,
                )

            status, payload = execute_tool(tool_name, tool_args)
            is_error = status == "error"
            return _jsonrpc_ok(
                req_id,
                {
                    "content": [{"type": "text", "text": json.dumps(payload, indent=2)}],
                    "structuredContent": payload,
                    "isError": is_error,
                    "_meta": {"served_by": instance_name},
                },
            )

        if method == "resources/list":
            if "read" not in scopes:
                return _jsonrpc_err(req_id, -32003, "Forbidden: 'read' scope required.", http_status=403)
            res_payload = [r.model_dump(mode="json", exclude_none=True) for r in _list_policy_resources()]
            return _jsonrpc_ok(req_id, {"resources": res_payload})

        if method == "resources/read":
            if "read" not in scopes:
                return _jsonrpc_err(req_id, -32003, "Forbidden: 'read' scope required.", http_status=403)
            uri = params.get("uri", "")
            try:
                text = _read_policy_resource(uri)
            except (ValueError, FileNotFoundError) as e:
                return _jsonrpc_err(req_id, -32602, str(e), http_status=404)
            return _jsonrpc_ok(
                req_id,
                {"contents": [{"uri": uri, "mimeType": "text/markdown", "text": text}]},
            )

        if method == "prompts/list":
            if "read" not in scopes:
                return _jsonrpc_err(req_id, -32003, "Forbidden: 'read' scope required.", http_status=403)
            prompts_payload = [p.model_dump(exclude_none=True) for p in _list_prompts()]
            return _jsonrpc_ok(req_id, {"prompts": prompts_payload})

        if method == "prompts/get":
            if "read" not in scopes:
                return _jsonrpc_err(req_id, -32003, "Forbidden: 'read' scope required.", http_status=403)
            p_name = params.get("name", "")
            p_args = params.get("arguments") or {}
            try:
                prompt_res = _get_prompt(p_name, p_args)
            except ValueError as e:
                return _jsonrpc_err(req_id, -32602, str(e), http_status=404)
            return _jsonrpc_ok(req_id, prompt_res.model_dump(exclude_none=True))

        return _jsonrpc_err(req_id, -32601, f"Method not found: '{method}'", http_status=404)

    async def health(request: Request) -> JSONResponse:
        return JSONResponse({"status": "ok", "server": instance_name, "spec": MCP_SPEC_VERSION})

    return Starlette(
        routes=[
            Route("/mcp", mcp_endpoint, methods=["POST"]),
            Route("/health", health, methods=["GET"]),
        ]
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Meridian Supply Co. MCP Server (meridian-ops)")
    parser.add_argument("--transport", choices=["stdio", "http"], default="stdio", help="MCP transport mode")
    parser.add_argument("--host", default="127.0.0.1", help="HTTP bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8765, help="HTTP bind port (default: 8765)")
    parser.add_argument("--name", default="meridian-ops", help="Server instance identifier")
    args = parser.parse_args()

    if args.transport == "stdio":
        mcp = create_stdio_mcp_server()
        mcp.run(transport="stdio")
    else:
        app = create_http_app(instance_name=args.name)
        uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
