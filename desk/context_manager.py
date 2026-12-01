from datetime import datetime, timezone
import json
from pathlib import Path
import re
from typing import Any
from desk.memory import (
    read_customer_memory,
    update_customer_memory,
    write_customer_memory,
)

WORKSPACE_DIR = Path("workspace")
TOOL_OUTPUTS_DIR = WORKSPACE_DIR / "tool_outputs"
SCRATCHPAD_PATH = WORKSPACE_DIR / "notes.md"

# Thresholds for context hygiene and rolling compaction
TOOL_OUTPUT_INLINE_MAX_CHARS = 1100
COMPACTION_HISTORY_TOKEN_THRESHOLD = 3600
KEEP_RECENT_MESSAGES = 6  # Preserve the last 3 assistant/user turns verbatim


def estimate_tokens(obj: Any) -> int:
    """Fast deterministic token estimator (~4 chars per token)."""
    if isinstance(obj, str):
        raw = obj
    else:
        raw = json.dumps(obj, default=str)
    return max(1, len(raw) // 4)


def _built_in_context_tools(tools_on_demand: bool) -> list[dict[str, Any]]:
    """Core context, scratchpad, and on-demand memory tools."""
    tools: list[dict[str, Any]] = []
    if tools_on_demand:
        tools.append(
            {
                "toolSpec": {
                    "name": "tool_search",
                    "description": (
                        "Search available MCP tools by keyword (e.g., 'orders', 'stock', 'catalog', 'policies', "
                        "'email', 'calculate', 'directory', 'file') and dynamically load their schemas into your active toolkit."
                    ),
                    "inputSchema": {
                        "json": {
                            "type": "object",
                            "properties": {
                                "query": {
                                    "type": "string",
                                    "description": "Keywords describing the capability or tool you need.",
                                }
                            },
                            "required": ["query"],
                        }
                    },
                }
            }
        )

    tools.extend(
        [
            {
                "toolSpec": {
                    "name": "read_tool_output",
                    "description": "Read a paginated slice of a large tool output that was offloaded to a file handle.",
                    "inputSchema": {
                        "json": {
                            "type": "object",
                            "properties": {
                                "handle": {"type": "string", "description": "File handle path returned by a truncated tool result."},
                                "offset": {"type": "integer", "description": "Character offset to start reading from (default 0)."},
                                "limit": {"type": "integer", "description": "Max characters to read (default 1500)."},
                            },
                            "required": ["handle"],
                        }
                    },
                }
            },
            {
                "toolSpec": {
                    "name": "update_scratchpad",
                    "description": (
                        "Write or append concise progress notes, discovered IDs, and open items to workspace/notes.md "
                        "so they survive context compaction."
                    ),
                    "inputSchema": {
                        "json": {
                            "type": "object",
                            "properties": {
                                "content": {"type": "string", "description": "Markdown notes to record."},
                                "mode": {
                                    "type": "string",
                                    "enum": ["append", "replace"],
                                    "description": "'append' to add new findings or 'replace' to rewrite the scratchpad.",
                                },
                            },
                            "required": ["content"],
                        }
                    },
                }
            },
            {
                "toolSpec": {
                    "name": "read_scratchpad",
                    "description": "Read current progress notes from workspace/notes.md.",
                    "inputSchema": {"json": {"type": "object", "properties": {}}},
                }
            },
            {
                "toolSpec": {
                    "name": "read_customer_memory",
                    "description": "Look up stored long-term preferences and facts for a specific customer.",
                    "inputSchema": {
                        "json": {
                            "type": "object",
                            "properties": {
                                "customer_name": {"type": "string", "description": "Customer company name."}
                            },
                            "required": ["customer_name"],
                        }
                    },
                }
            },
            {
                "toolSpec": {
                    "name": "write_customer_memory",
                    "description": (
                        "Persist a durable customer preference or operational fact across sessions. "
                        "Never store PII/SSNs, payment cards, passwords/tokens, medical info, or unverified rumors."
                    ),
                    "inputSchema": {
                        "json": {
                            "type": "object",
                            "properties": {
                                "customer_name": {"type": "string"},
                                "fact": {"type": "string", "description": "Concise durable fact or preference."},
                                "category": {
                                    "type": "string",
                                    "description": "Category such as 'courier_preference', 'billing', or 'sla'.",
                                },
                            },
                            "required": ["customer_name", "fact"],
                        }
                    },
                }
            },
            {
                "toolSpec": {
                    "name": "update_customer_memory",
                    "description": "Update an existing stored customer memory entry by fact_id.",
                    "inputSchema": {
                        "json": {
                            "type": "object",
                            "properties": {
                                "customer_name": {"type": "string"},
                                "fact_id": {"type": "string"},
                                "new_fact": {"type": "string"},
                            },
                            "required": ["customer_name", "fact_id", "new_fact"],
                        }
                    },
                }
            },
        ]
    )
    return tools


class ContextEngineeringManager:
    """
    Manages the agent's context window as an explicit token budget:
      1. Budget Meter (system / tools / history / tool_results + cache metrics)
      2. Tools on Demand (`tool_search` dynamic schema loading)
      3. Tool-Result Hygiene (truncation + file spillover handle)
      4. Scratchpad (`workspace/notes.md`)
      5. Rolling Compaction (summarizes older turns & clears stale tool results)
      6. Prompt Caching (`cachePoint` on stable system + tool prefix)
    """

    def __init__(
        self,
        all_mcp_tools: list[dict[str, Any]],
        tools_on_demand: bool = True,
        enable_compaction: bool = True,
        enable_hygiene: bool = True,
        enable_prompt_caching: bool = True,
        compaction_threshold_tokens: int = COMPACTION_HISTORY_TOKEN_THRESHOLD,
        inline_max_chars: int = TOOL_OUTPUT_INLINE_MAX_CHARS,
    ) -> None:
        self.tools_on_demand = tools_on_demand
        self.enable_compaction = enable_compaction
        self.enable_hygiene = enable_hygiene
        self.enable_prompt_caching = enable_prompt_caching
        self.compaction_threshold_tokens = compaction_threshold_tokens
        self.inline_max_chars = inline_max_chars

        # Map tool_name -> full Bedrock toolSpec dict
        self._mcp_catalog: dict[str, dict[str, Any]] = {
            t["toolSpec"]["name"]: t for t in all_mcp_tools
        }
        self._loaded_mcp_names: set[str] = (
            set() if tools_on_demand else set(self._mcp_catalog.keys())
        )
        self._builtin_tools = _built_in_context_tools(tools_on_demand=tools_on_demand)
        self._builtin_names = {t["toolSpec"]["name"] for t in self._builtin_tools}

        self.step_metrics: list[dict[str, Any]] = []
        self.compaction_count = 0
        self._call_counter = 0

        WORKSPACE_DIR.mkdir(parents=True, exist_ok=True)
        TOOL_OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)

    def reset_scratchpad(self, goal: str) -> None:
        header = (
            f"# Desk Working Scratchpad\n"
            f"- Started: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%SZ')}\n"
            f"- Original Goal: {goal}\n\n"
            f"## Progress & Verified Findings\n"
        )
        SCRATCHPAD_PATH.write_text(header, encoding="utf-8")

    def build_system_blocks(self, base_system_blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
        blocks = list(base_system_blocks)
        if self.enable_prompt_caching:
            blocks.append({"cachePoint": {"type": "default"}})
        return blocks

    def build_tool_config(self) -> dict[str, Any]:
        tools: list[dict[str, Any]] = list(self._builtin_tools)
        for name in sorted(self._loaded_mcp_names):
            if name in self._mcp_catalog:
                tools.append(self._mcp_catalog[name])
        if self.enable_prompt_caching and tools:
            tools.append({"cachePoint": {"type": "default"}})
        return {"tools": tools}

    def is_local_context_tool(self, tool_name: str) -> bool:
        return tool_name in self._builtin_names

    def execute_local_tool(self, tool_name: str, arguments: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        if tool_name == "tool_search":
            query = str(arguments.get("query", "")).strip()
            return "success", self._search_and_load_tools(query)

        if tool_name == "read_tool_output":
            handle = str(arguments.get("handle", ""))
            offset = int(arguments.get("offset", 0))
            limit = int(arguments.get("limit", 1500))
            path = Path(handle)
            if not path.exists() or TOOL_OUTPUTS_DIR.resolve() not in path.resolve().parents:
                return "error", {"error": f"Invalid or missing tool output handle: '{handle}'"}
            full_text = path.read_text(encoding="utf-8")
            chunk = full_text[offset : offset + limit]
            return "success", {
                "handle": handle,
                "offset": offset,
                "returned_chars": len(chunk),
                "total_chars": len(full_text),
                "has_more": (offset + limit) < len(full_text),
                "content": chunk,
            }

        if tool_name == "update_scratchpad":
            content = str(arguments.get("content", "")).strip()
            mode = str(arguments.get("mode", "append")).lower()
            if mode == "replace":
                SCRATCHPAD_PATH.write_text(content + "\n", encoding="utf-8")
            else:
                existing = SCRATCHPAD_PATH.read_text(encoding="utf-8") if SCRATCHPAD_PATH.exists() else ""
                SCRATCHPAD_PATH.write_text(existing.rstrip() + "\n" + content + "\n", encoding="utf-8")
            return "success", {"status": "updated", "path": str(SCRATCHPAD_PATH), "chars": SCRATCHPAD_PATH.stat().st_size}

        if tool_name == "read_scratchpad":
            text = SCRATCHPAD_PATH.read_text(encoding="utf-8") if SCRATCHPAD_PATH.exists() else "(empty scratchpad)"
            return "success", {"path": str(SCRATCHPAD_PATH), "content": text}

        if tool_name == "read_customer_memory":
            return "success", read_customer_memory(str(arguments.get("customer_name", "")))

        if tool_name == "write_customer_memory":
            res = write_customer_memory(
                customer_name=str(arguments.get("customer_name", "")),
                fact=str(arguments.get("fact", "")),
                category=str(arguments.get("category", "preference")),
            )
            return ("success" if res.get("saved") else "error"), res

        if tool_name == "update_customer_memory":
            res = update_customer_memory(
                customer_name=str(arguments.get("customer_name", "")),
                fact_id=str(arguments.get("fact_id", "")),
                new_fact=str(arguments.get("new_fact", "")),
            )
            return ("success" if res.get("updated") else "error"), res

        return "error", {"error": f"Unknown context tool '{tool_name}'"}

    def _search_and_load_tools(self, query: str) -> dict[str, Any]:
        tokens = [tok for tok in re.split(r"[^a-z0-9_]+", query.lower()) if tok]
        scored: list[tuple[int, str, str]] = []
        for name, spec_wrap in self._mcp_catalog.items():
            spec = spec_wrap["toolSpec"]
            haystack = f"{name} {spec.get('description', '')}".lower()
            score = sum(3 if tok in name.lower() else (1 if tok in haystack else 0) for tok in tokens)
            if score > 0 or not tokens:
                scored.append((score, name, spec.get("description", "")))

        scored.sort(key=lambda x: (-x[0], x[1]))
        top_matches = scored[:5]
        newly_loaded = []
        for _, name, _ in top_matches:
            if name not in self._loaded_mcp_names:
                self._loaded_mcp_names.add(name)
                newly_loaded.append(name)

        return {
            "query": query,
            "matched_tools": [{"name": n, "description": d[:140]} for _, n, d in top_matches],
            "newly_loaded": newly_loaded,
            "active_mcp_tools": sorted(self._loaded_mcp_names),
            "total_available_mcp_tools": len(self._mcp_catalog),
            "note": "Matched tool schemas are now loaded and callable on your next step.",
        }

    def apply_tool_result_hygiene(self, tool_name: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Truncate oversized payloads, spill full JSON to disk, and return a compact summary + handle."""
        if not self.enable_hygiene:
            return payload

        raw = json.dumps(payload, indent=2, default=str)
        if len(raw) <= self.inline_max_chars:
            return payload

        self._call_counter += 1
        handle_path = TOOL_OUTPUTS_DIR / f"call_{self._call_counter:03d}_{tool_name}.json"
        handle_path.write_text(raw, encoding="utf-8")

        # Build concise structural summary
        summary_hints: dict[str, Any] = {}
        if isinstance(payload, dict):
            for k, v in payload.items():
                if isinstance(v, list):
                    summary_hints[k] = f"list[{len(v)} items]"
                elif isinstance(v, (str, int, float, bool)) or v is None:
                    summary_hints[k] = str(v)[:120]

        preview = raw[:550] + "\n... [TRUNCATED]"
        return {
            "_truncated": True,
            "tool": tool_name,
            "total_chars": len(raw),
            "handle": str(handle_path),
            "summary": summary_hints,
            "preview": preview,
            "hint": f"Call read_tool_output(handle='{handle_path}', offset=550, limit=1500) only if you need more detail.",
        }

    def measure_breakdown(
        self,
        system_blocks: list[dict[str, Any]],
        tool_config: dict[str, Any],
        messages: list[dict[str, Any]],
    ) -> dict[str, int]:
        sys_tok = estimate_tokens(system_blocks)
        tool_tok = estimate_tokens(tool_config)

        hist_tok = 0
        tr_tok = 0
        for msg in messages:
            for block in msg.get("content", []):
                if "toolResult" in block:
                    tr_tok += estimate_tokens(block["toolResult"])
                else:
                    hist_tok += estimate_tokens(block)

        return {
            "system_tokens": sys_tok,
            "tool_def_tokens": tool_tok,
            "history_tokens": hist_tok,
            "tool_result_tokens": tr_tok,
            "estimated_total_in": sys_tok + tool_tok + hist_tok + tr_tok,
        }

    def maybe_compact(
        self,
        messages: list[dict[str, Any]],
        original_goal: str,
        summarizer_fn,
    ) -> tuple[list[dict[str, Any]], bool]:
        """
        When history + tool_result tokens exceed threshold, summarize older turns,
        clear stale tool outputs, and re-inject workspace/notes.md.
        """
        if not self.enable_compaction or len(messages) <= KEEP_RECENT_MESSAGES + 1:
            return messages, False

        # Ensure split point never separates an assistant toolUse from its following user toolResult
        def _has_tool_result(msg: dict[str, Any]) -> bool:
            return any("toolResult" in b for b in msg.get("content", []))

        split_idx = len(messages) - KEEP_RECENT_MESSAGES
        while split_idx > 1 and (
            messages[split_idx]["role"] != "user" or _has_tool_result(messages[split_idx])
        ):
            split_idx -= 1

        # If all user messages in the slice are toolResults, split cleanly right before an assistant message
        if split_idx <= 1:
            split_idx = len(messages) - KEEP_RECENT_MESSAGES
            while split_idx > 1 and messages[split_idx]["role"] != "assistant":
                split_idx -= 1
            if split_idx <= 1:
                return messages, False
            # Drop the dummy assistant ack when recent_slice already starts with assistant
            older_slice = messages[1:split_idx]
            recent_slice = messages[split_idx:]
            older_tokens = estimate_tokens(older_slice)
            if older_tokens < self.compaction_threshold_tokens:
                return messages, False
            digest_lines = []
            for m in older_slice:
                role = m["role"]
                for b in m.get("content", []):
                    if "text" in b:
                        digest_lines.append(f"[{role}] {b['text'][:400]}")
                    elif "toolUse" in b:
                        tu = b["toolUse"]
                        digest_lines.append(f"[toolUse] {tu['name']}({json.dumps(tu.get('input', {}))[:180]})")
                    elif "toolResult" in b:
                        tr = b["toolResult"]
                        digest_lines.append(f"[toolResult:{tr.get('status')}] {json.dumps(tr.get('content', []))[:280]}")
            compact_prompt = (
                "Summarize the following completed agent turns into a tight, factual working checkpoint.\n"
                "Preserve: (1) exact verbatim original goal, (2) decisions made, (3) every verified order ID, SKU, "
                "stock count, restock ETA, and policy citation, and (4) remaining open items.\n"
                "Discard empty searches and verbose JSON boilerplate. Keep under 220 words.\n\n"
                f"ORIGINAL GOAL: {original_goal}\n\n"
                "OLDER TURNS:\n" + "\n".join(digest_lines)
            )
            summary_text = summarizer_fn(compact_prompt)
            scratchpad_text = SCRATCHPAD_PATH.read_text(encoding="utf-8") if SCRATCHPAD_PATH.exists() else ""
            self.compaction_count += 1
            compacted_messages = [
                messages[0],
                {
                    "role": "user",
                    "content": [
                        {
                            "text": (
                                f"[COMPACTED WORKING MEMORY #{self.compaction_count}]\n"
                                f"{summary_text}\n\n"
                                f"[SCRATCHPAD SNAPSHOT ({SCRATCHPAD_PATH})]\n"
                                f"{scratchpad_text[:1200]}"
                            )
                        }
                    ],
                },
            ] + recent_slice
            return compacted_messages, True

        older_slice = messages[1:split_idx]
        recent_slice = messages[split_idx:]

        older_tokens = estimate_tokens(older_slice)
        if older_tokens < self.compaction_threshold_tokens:
            return messages, False

        # Serialize older slice concisely for compaction summary
        digest_lines: list[str] = []
        for m in older_slice:
            role = m["role"]
            for b in m.get("content", []):
                if "text" in b:
                    digest_lines.append(f"[{role}] {b['text'][:400]}")
                elif "toolUse" in b:
                    tu = b["toolUse"]
                    digest_lines.append(f"[toolUse] {tu['name']}({json.dumps(tu.get('input', {}))[:180]})")
                elif "toolResult" in b:
                    tr = b["toolResult"]
                    digest_lines.append(f"[toolResult:{tr.get('status')}] {json.dumps(tr.get('content', []))[:280]}")

        compact_prompt = (
            "Summarize the following completed agent turns into a tight, factual working checkpoint.\n"
            "Preserve: (1) exact verbatim original goal, (2) decisions made, (3) every verified order ID, SKU, "
            "stock count, restock ETA, and policy citation, and (4) remaining open items.\n"
            "Discard empty searches and verbose JSON boilerplate. Keep under 220 words.\n\n"
            f"ORIGINAL GOAL: {original_goal}\n\n"
            "OLDER TURNS:\n" + "\n".join(digest_lines)
        )
        summary_text = summarizer_fn(compact_prompt)
        scratchpad_text = SCRATCHPAD_PATH.read_text(encoding="utf-8") if SCRATCHPAD_PATH.exists() else ""

        self.compaction_count += 1
        compacted_messages: list[dict[str, Any]] = [
            messages[0],  # Always anchor the original user instruction at index 0
            {
                "role": "user",
                "content": [
                    {
                        "text": (
                            f"[COMPACTED WORKING MEMORY #{self.compaction_count}]\n"
                            f"{summary_text}\n\n"
                            f"[SCRATCHPAD SNAPSHOT ({SCRATCHPAD_PATH})]\n"
                            f"{scratchpad_text[:1200]}"
                        )
                    }
                ],
            },
            {
                "role": "assistant",
                "content": [{"text": "Understood. Working memory compacted and scratchpad re-loaded; continuing task."}],
            },
        ] + recent_slice

        return compacted_messages, True

    def record_step(
        self,
        step: int,
        breakdown: dict[str, int],
        usage: dict[str, Any],
        compacted: bool,
    ) -> dict[str, Any]:
        actual_in = usage.get("inputTokens", 0)
        actual_out = usage.get("outputTokens", 0)
        cache_read = usage.get("cacheReadInputTokens", 0)
        cache_write = usage.get("cacheWriteInputTokens", 0)

        # Sonnet pricing: $2.00/M normal input, $0.20/M cache read (90% discount), $2.50/M cache write, $10.00/M output
        cost_usd = (
            (actual_in * 2.00 / 1_000_000)
            + (cache_read * 0.20 / 1_000_000)
            + (cache_write * 2.50 / 1_000_000)
            + (actual_out * 10.00 / 1_000_000)
        )
        uncached_equiv_cost = (
            ((actual_in + cache_read + cache_write) * 2.00 / 1_000_000)
            + (actual_out * 10.00 / 1_000_000)
        )
        cache_savings_usd = max(0.0, uncached_equiv_cost - cost_usd)

        row = {
            "step": step,
            **breakdown,
            "actual_input_tokens": actual_in,
            "cache_read_tokens": cache_read,
            "cache_write_tokens": cache_write,
            "output_tokens": actual_out,
            "loaded_mcp_tools": len(self._loaded_mcp_names),
            "compacted": compacted,
            "step_cost_usd": round(cost_usd, 6),
            "cache_savings_usd": round(cache_savings_usd, 6),
        }
        self.step_metrics.append(row)
        return row
