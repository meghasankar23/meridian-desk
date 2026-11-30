import json
import os
from pathlib import Path
import subprocess
from typing import Any
import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

DEFAULT_CONFIG_PATH = Path("mcp_servers.json")
MCP_SPEC_VERSION = "2026-07-28"


def _sanitize_schema_for_bedrock(schema: dict[str, Any]) -> dict[str, Any]:
    """Ensure JSON schema returned by third-party MCP servers is valid for Bedrock toolSpec."""
    if not isinstance(schema, dict):
        return {"type": "object", "properties": {}}
    cleaned = dict(schema)
    cleaned.setdefault("type", "object")
    if cleaned["type"] == "object" and "properties" not in cleaned:
        cleaned["properties"] = {}
    cleaned.pop("$schema", None)
    return cleaned


def _unwrap_exception(exc: BaseException) -> str:
    if isinstance(exc, BaseExceptionGroup) and exc.exceptions:
        return _unwrap_exception(exc.exceptions[0])
    return f"{type(exc).__name__}: {exc}"


class MCPClientManager:
    """
    Discovers tools, resources, and prompts across configured MCP servers
    (both stdio and stateless 2026-07-28 Streamable HTTP) with zero hard-coded business logic.
    """

    def __init__(self, config_path: Path = DEFAULT_CONFIG_PATH) -> None:
        self.config_path = config_path
        self._stdio_configs: dict[str, StdioServerParameters] = {}
        self._http_servers: dict[str, dict[str, Any]] = {}
        self._http_client: httpx.AsyncClient | None = None

        self._tool_routes: dict[str, tuple[str, str]] = {}
        self._bedrock_tools: list[dict[str, Any]] = []
        self._discovered_resources: list[dict[str, Any]] = []
        self._discovered_prompts: list[dict[str, Any]] = []

    async def __aenter__(self) -> "MCPClientManager":
        if not self.config_path.exists():
            raise FileNotFoundError(f"MCP config file not found: {self.config_path}")

        raw_cfg = json.loads(self.config_path.read_text(encoding="utf-8"))
        servers = raw_cfg.get("mcpServers", {})
        self._http_client = httpx.AsyncClient(timeout=20.0)

        seen_tool_names: set[str] = set()

        for server_name, cfg in servers.items():
            if cfg.get("enabled", True) is False:
                continue

            transport = cfg.get("transport", "stdio").lower()
            if transport == "stdio":
                cmd = cfg["command"]
                args = cfg.get("args", [])
                env = {**os.environ, **cfg.get("env", {})}
                params = StdioServerParameters(command=cmd, args=args, env=env)
                self._stdio_configs[server_name] = params

                tools_list = []
                res_list = []
                prm_list = []
                try:
                    async with stdio_client(params, errlog=subprocess.DEVNULL) as (read_stream, write_stream):
                        async with ClientSession(read_stream, write_stream) as session:
                            await session.initialize()
                            tools_resp = await session.list_tools()
                            tools_list = list(tools_resp.tools)
                            try:
                                res_resp = await session.list_resources()
                                res_list = list(res_resp.resources)
                            except Exception:
                                pass
                            try:
                                prm_resp = await session.list_prompts()
                                prm_list = list(prm_resp.prompts)
                            except Exception:
                                pass
                except BaseException:
                    if not tools_list:
                        raise

                for t in tools_list:
                    schema = getattr(t, "input_schema", None) or getattr(t, "inputSchema", {})
                    exposed_name = self._register_tool(
                        server_name=server_name,
                        orig_name=t.name,
                        description=t.description or f"MCP tool '{t.name}' from {server_name}",
                        input_schema=schema,
                        seen_names=seen_tool_names,
                    )
                    seen_tool_names.add(exposed_name)

                for r in res_list:
                    self._discovered_resources.append(
                        {"server": server_name, "uri": str(r.uri), "name": r.name}
                    )
                for p in prm_list:
                    self._discovered_prompts.append(
                        {"server": server_name, "name": p.name, "description": p.description}
                    )

            elif transport == "http":
                self._http_servers[server_name] = {
                    "url": cfg["url"],
                    "headers": cfg.get("headers", {}),
                }
                tools_data = await self._http_rpc(server_name, "tools/list", {})
                for t in tools_data.get("tools", []):
                    exposed_name = self._register_tool(
                        server_name=server_name,
                        orig_name=t["name"],
                        description=t.get("description") or f"MCP tool '{t['name']}' from {server_name}",
                        input_schema=t.get("inputSchema", {}),
                        seen_names=seen_tool_names,
                    )
                    seen_tool_names.add(exposed_name)
            else:
                raise ValueError(f"Unsupported MCP transport '{transport}' for server '{server_name}'.")

        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        if self._http_client is not None:
            await self._http_client.aclose()

    def _register_tool(
        self,
        server_name: str,
        orig_name: str,
        description: str,
        input_schema: dict[str, Any],
        seen_names: set[str],
    ) -> str:
        exposed_name = orig_name if orig_name not in seen_names else f"{server_name}__{orig_name}"
        self._tool_routes[exposed_name] = (server_name, orig_name)
        self._bedrock_tools.append(
            {
                "toolSpec": {
                    "name": exposed_name,
                    "description": f"[{server_name}] {description}",
                    "inputSchema": {"json": _sanitize_schema_for_bedrock(input_schema)},
                }
            }
        )
        return exposed_name

    async def _http_rpc(self, server_name: str, method: str, params: dict[str, Any]) -> dict[str, Any]:
        assert self._http_client is not None
        srv = self._http_servers[server_name]
        headers = {
            "Content-Type": "application/json",
            "MCP-Protocol-Version": MCP_SPEC_VERSION,
            **srv["headers"],
        }
        payload = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        resp = await self._http_client.post(srv["url"], headers=headers, json=payload)
        if resp.status_code >= 400:
            raise RuntimeError(f"HTTP {resp.status_code} from '{server_name}': {resp.text}")
        data = resp.json()
        if "error" in data:
            raise RuntimeError(f"MCP error from '{server_name}': {data['error'].get('message', data['error'])}")
        return data.get("result", {})

    @property
    def bedrock_tool_config(self) -> dict[str, Any]:
        return {"tools": self._bedrock_tools}

    @property
    def summary(self) -> dict[str, Any]:
        return {
            "servers": list(self._stdio_configs.keys()) + list(self._http_servers.keys()),
            "tool_count": len(self._bedrock_tools),
            "tools": [t["toolSpec"]["name"] for t in self._bedrock_tools],
            "resources": self._discovered_resources,
            "prompts": self._discovered_prompts,
        }

    async def get_prompt_text(self, server_name: str, prompt_name: str, arguments: dict[str, str]) -> str:
        if server_name in self._stdio_configs:
            params = self._stdio_configs[server_name]
            text_out: str | None = None
            try:
                async with stdio_client(params, errlog=subprocess.DEVNULL) as (r, w):
                    async with ClientSession(r, w) as session:
                        await session.initialize()
                        res = await session.get_prompt(prompt_name, arguments=arguments)
                        text_out = "\n".join(getattr(m.content, "text", str(m.content)) for m in res.messages)
            except BaseException:
                if text_out is None:
                    raise
            return text_out or ""
        if server_name in self._http_servers:
            res = await self._http_rpc(server_name, "prompts/get", {"name": prompt_name, "arguments": arguments})
            return "\n".join(m["content"]["text"] for m in res.get("messages", []))
        raise ValueError(f"Server '{server_name}' not connected.")

    async def call_tool(self, exposed_name: str, arguments: Any) -> tuple[str, dict[str, Any]]:
        if not isinstance(arguments, dict):
            return "error", {"error": f"Expected JSON object arguments, got {type(arguments).__name__}"}

        route = self._tool_routes.get(exposed_name)
        if not route:
            return "error", {
                "error": f"Unknown MCP tool '{exposed_name}'. Available tools: {sorted(self._tool_routes.keys())}"
            }

        server_name, orig_name = route
        try:
            if server_name in self._stdio_configs:
                params = self._stdio_configs[server_name]
                outcome: tuple[str, dict[str, Any]] | None = None
                try:
                    async with stdio_client(params, errlog=subprocess.DEVNULL) as (r, w):
                        async with ClientSession(r, w) as session:
                            await session.initialize()
                            result = await session.call_tool(orig_name, arguments)
                            is_err = getattr(result, "is_error", getattr(result, "isError", False))
                            if is_err:
                                err_text = "\n".join(getattr(c, "text", str(c)) for c in result.content)
                                outcome = ("error", {"error": err_text or f"Tool '{orig_name}' reported an error."})
                            else:
                                sc = getattr(result, "structured_content", None) or getattr(result, "structuredContent", None)
                                if sc is not None:
                                    outcome = ("success", sc)
                                else:
                                    texts = [getattr(c, "text", str(c)) for c in result.content]
                                    combined = "\n".join(texts).strip()
                                    try:
                                        parsed = json.loads(combined)
                                        outcome = ("success", parsed if isinstance(parsed, dict) else {"result": parsed})
                                    except json.JSONDecodeError:
                                        outcome = ("success", {"text": combined})
                except BaseException as exc:
                    if outcome is not None:
                        return outcome
                    return "error", {"error": f"MCP call '{server_name}.{orig_name}' failed: {_unwrap_exception(exc)}"}

                if outcome is not None:
                    return outcome

            if server_name in self._http_servers:
                res = await self._http_rpc(
                    server_name, "tools/call", {"name": orig_name, "arguments": arguments}
                )
                if res.get("isError"):
                    err_text = "\n".join(c.get("text", str(c)) for c in res.get("content", []))
                    return "error", {"error": err_text}
                if "structuredContent" in res:
                    return "success", res["structuredContent"]
                return "success", {"content": res.get("content", [])}

        except BaseException as e:
            return "error", {"error": f"MCP call '{server_name}.{orig_name}' failed: {_unwrap_exception(e)}"}

        return "error", {"error": f"No active transport for server '{server_name}'."}
