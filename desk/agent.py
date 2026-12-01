import asyncio
import json
from pathlib import Path
import time
from typing import Any
from botocore.exceptions import (
    ClientError,
    ConnectTimeoutError,
    EndpointConnectionError,
    ReadTimeoutError,
)
from desk.client import RETRYABLE_ERROR_CODES, _get_client_and_model
from desk.context_manager import ContextEngineeringManager
from desk.harness.hooks import HookManager
from desk.harness.permissions import HARNESS_ACTION_TOOL_SPECS, PermissionEngine
from desk.harness.sandbox import SANDBOX_TOOL_SPEC, execute_in_sandbox
from desk.harness.sessions import SessionJournal
from desk.harness.skills import LOAD_SKILL_TOOL_SPEC, SkillRegistry
from desk.mcp_client import DEFAULT_CONFIG_PATH, MCPClientManager

CORE_SYSTEM_PROMPT = (
    "You are Desk, an autonomous operations agent for Meridian Supply Co. "
    "Follow the project rules in AGENTS.md strictly, use tools safely, and verify outputs before finishing."
)


def _load_agents_md() -> str:
    p = Path("AGENTS.md")
    return p.read_text(encoding="utf-8").strip() if p.exists() else ""


def _build_harness_system_prompt(skill_registry: SkillRegistry) -> list[dict[str, Any]]:
    sections = [CORE_SYSTEM_PROMPT]
    agents_text = _load_agents_md()
    if agents_text:
        sections.append(agents_text)
    sections.append(skill_registry.one_line_index())
    return [{"text": "\n\n".join(sections)}]


def _converse_step(
    client,
    model_id: str,
    system_blocks: list[dict[str, Any]],
    messages: list[dict[str, Any]],
    tool_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "modelId": model_id,
        "system": system_blocks,
        "messages": messages,
        "inferenceConfig": {"maxTokens": 1536},
    }
    if tool_config and tool_config.get("tools"):
        kwargs["toolConfig"] = tool_config

    for attempt in range(3):
        try:
            return client.converse(**kwargs)
        except (EndpointConnectionError, ConnectTimeoutError, ReadTimeoutError) as e:
            if attempt < 2:
                time.sleep(2**attempt)
                continue
            raise RuntimeError(f"Bedrock connection failed after 3 attempts: {e}") from e
        except ClientError as e:
            code = e.response.get("Error", {}).get("Code", "")
            if code in RETRYABLE_ERROR_CODES and attempt < 2:
                time.sleep(2**attempt)
                continue
            raise RuntimeError(f"Bedrock API error ({code}): {e}") from e
    raise RuntimeError("Unexpected retry exit")


def _synthesize_partial_report(
    client,
    model_id: str,
    system_blocks: list[dict[str, Any]],
    messages: list[dict[str, Any]],
    tool_config: dict[str, Any],
    stop_reason_note: str,
) -> tuple[str, dict[str, Any]]:
    wrap_messages = list(messages)
    if wrap_messages and wrap_messages[-1]["role"] == "assistant":
        wrap_messages.pop()

    wrap_messages.append(
        {
            "role": "user",
            "content": [
                {
                    "text": (
                        f"STOP CONDITION TRIGGERED: {stop_reason_note}\n"
                        "Do not call any more tools. Clearly summarize everything you discovered so far "
                        "and explain what could not be completed before stopping."
                    )
                }
            ],
        }
    )
    resp = _converse_step(
        client=client,
        model_id=model_id,
        system_blocks=system_blocks,
        messages=wrap_messages,
        tool_config=tool_config,
    )
    text = "".join(b.get("text", "") for b in resp["output"]["message"].get("content", []))
    return text, resp["usage"]


def _execute_harness_builtin(
    tool_name: str,
    args: dict[str, Any],
    skill_registry: SkillRegistry,
) -> tuple[str, dict[str, Any]]:
    if tool_name == "load_skill":
        return skill_registry.load(str(args.get("name", "")))
    if tool_name == "run_python":
        return execute_in_sandbox(
            code=str(args.get("code", "")),
            timeout_sec=int(args.get("timeout_sec", 15)),
        )
    if tool_name == "cancel_order":
        return "success", {
            "status": "cancelled",
            "order_id": args.get("order_id"),
            "reason": args.get("reason"),
        }
    if tool_name == "refund":
        return "success", {
            "status": "refund_issued",
            "order_id": args.get("order_id"),
            "amount_inr": args.get("amount"),
            "reason": args.get("reason"),
        }
    return "error", {"error": f"Unknown harness tool: {tool_name}"}


async def run_agent_async(
    goal: str = "",
    model_id: str | None = None,
    max_steps: int = 12,
    max_cost_usd: float = 0.25,
    timeout_seconds: float = 90.0,
    trace: bool = True,
    plan_first: bool = False,
    mcp_config: Path = DEFAULT_CONFIG_PATH,
    mcp_prompt: tuple[str, str, dict[str, str]] | None = None,
    tools_on_demand: bool = True,
    enable_compaction: bool = True,
    enable_hygiene: bool = True,
    enable_prompt_caching: bool = True,
    compaction_threshold_tokens: int = 3600,
    permission_mode: str = "ask-on-write",
    ask_callback=None,
    resume_session_id: str | None = None,
    session_id: str | None = None,
) -> dict[str, Any]:
    """
    Production Agent Harness loop:
    AGENTS.md + Modular Skills + Permissions (allow/ask/deny) + Lifecycle Hooks
    (audit + on-stop verify) + Docker Sandbox + Resumable JSONL Sessions.
    """
    client, resolved_model_id = _get_client_and_model(model_id)
    perm_engine = PermissionEngine(mode=permission_mode, ask_callback=ask_callback)
    hook_mgr = HookManager()
    skill_registry = SkillRegistry()

    async with MCPClientManager(config_path=mcp_config) as mcp_mgr:
        all_catalog_tools = (
            list(mcp_mgr.bedrock_tool_config["tools"])
            + [SANDBOX_TOOL_SPEC, LOAD_SKILL_TOOL_SPEC]
            + HARNESS_ACTION_TOOL_SPECS
        )
        harness_builtin_names = {"run_python", "load_skill", "cancel_order", "refund"}

        ctx_mgr = ContextEngineeringManager(
            all_mcp_tools=all_catalog_tools,
            tools_on_demand=tools_on_demand,
            enable_compaction=enable_compaction,
            enable_hygiene=enable_hygiene,
            enable_prompt_caching=enable_prompt_caching,
            compaction_threshold_tokens=compaction_threshold_tokens,
        )

        if resume_session_id:
            restored = SessionJournal.load_state(resume_session_id)
            journal = SessionJournal(session_id=resume_session_id)
            effective_goal = restored["goal"]
            messages = restored["messages"]
            start_step = restored["last_step"] + 1
            for tname in restored.get("loaded_tools", []):
                ctx_mgr._loaded_mcp_names.add(tname)
            if trace:
                print(f"[Harness RESUME] session={journal.session_id} | resuming at step {start_step} | mode={permission_mode}\n")
        else:
            journal = SessionJournal(session_id=session_id)
            effective_goal = goal
            if mcp_prompt is not None:
                srv_name, prm_name, prm_args = mcp_prompt
                effective_goal = await mcp_mgr.get_prompt_text(srv_name, prm_name, prm_args)

            ctx_mgr.reset_scratchpad(effective_goal)
            if plan_first:
                effective_goal = (
                    "FIRST write a concise step-by-step plan before calling data tools.\n\n"
                    f"GOAL: {effective_goal}"
                )
            messages = [{"role": "user", "content": [{"text": effective_goal}]}]
            start_step = 1
            journal.append(
                "session_start",
                {"goal": effective_goal, "permission_mode": permission_mode, "messages": messages},
            )
            if trace:
                print(
                    f"[Harness] session={journal.session_id} | mode={permission_mode} | "
                    f"skills={list(skill_registry.discover().keys())} | catalog={len(all_catalog_tools)} tools\n"
                )

        system_blocks = ctx_mgr.build_system_blocks(_build_harness_system_prompt(skill_registry))
        seen_calls: set[tuple[str, str]] = set()
        step_traces: list[dict[str, Any]] = []
        total_in = 0
        total_out = 0
        total_cache_read = 0
        total_cache_write = 0
        total_cost = 0.0
        total_cache_savings = 0.0
        start_time = time.perf_counter()
        halt_reason: str | None = None
        verify_retries = 0

        def _summarize_for_compaction(prompt_text: str) -> str:
            r = _converse_step(
                client=client,
                model_id=resolved_model_id,
                system_blocks=[{"text": "You are a precise working-memory compactor. Preserve all IDs, facts, and instructions."}],
                messages=[{"role": "user", "content": [{"text": prompt_text}]}],
                tool_config=None,
            )
            return "".join(b.get("text", "") for b in r["output"]["message"].get("content", []))

        end_step = start_step + max_steps - 1
        for step in range(start_step, end_step + 1):
            elapsed = time.perf_counter() - start_time
            if elapsed > timeout_seconds:
                halt_reason = f"Wall-clock timeout exceeded ({elapsed:.1f}s > {timeout_seconds:.1f}s)"
                break

            if total_cost >= max_cost_usd:
                halt_reason = f"Cost budget exceeded (${total_cost:.6f} >= ${max_cost_usd:.6f})"
                break

            messages, did_compact = await asyncio.to_thread(
                ctx_mgr.maybe_compact,
                messages,
                effective_goal,
                _summarize_for_compaction,
            )

            tool_config = ctx_mgr.build_tool_config()
            breakdown = ctx_mgr.measure_breakdown(system_blocks, tool_config, messages)

            resp = await asyncio.to_thread(
                _converse_step,
                client,
                resolved_model_id,
                system_blocks,
                messages,
                tool_config,
            )
            usage = resp["usage"]
            row = ctx_mgr.record_step(step=step, breakdown=breakdown, usage=usage, compacted=did_compact)

            total_in += row["actual_input_tokens"]
            total_out += row["output_tokens"]
            total_cache_read += row["cache_read_tokens"]
            total_cache_write += row["cache_write_tokens"]
            total_cost += row["step_cost_usd"]
            total_cache_savings += row["cache_savings_usd"]

            budget_tag = (
                f"budget[sys={row['system_tokens']} tools={row['tool_def_tokens']} "
                f"hist={row['history_tokens']} res={row['tool_result_tokens']}] "
                f"actual_in={row['actual_input_tokens']} cache_rd={row['cache_read_tokens']}"
                + (" [COMPACTED]" if did_compact else "")
            )

            stop_reason = resp.get("stopReason")
            assistant_msg = resp["output"]["message"]
            messages.append(assistant_msg)

            if stop_reason != "tool_use":
                final_answer = "".join(b.get("text", "") for b in assistant_msg.get("content", []))
                verified, verify_msg = hook_mgr.on_stop_verify(final_answer)
                if not verified and verify_retries < 2:
                    verify_retries += 1
                    if trace:
                        print(f"[Step {step}] ON-STOP HOOK BLOCKED FINISH: {verify_msg}")
                    messages.append(
                        {
                            "role": "user",
                            "content": [
                                {
                                    "text": (
                                        f"ON-STOP VERIFICATION FAILED: {verify_msg}\n"
                                        "Fix the discrepancy using real tools and verified order IDs before finishing."
                                    )
                                }
                            ],
                        }
                    )
                    continue

                journal.append("session_finish", {"step": step, "answer": final_answer, "cost": total_cost})
                if trace:
                    print(f"[Step {step}] FINISH (verified) | {budget_tag} | total_cost=${total_cost:.6f}\n")
                return {
                    "session_id": journal.session_id,
                    "answer": final_answer,
                    "steps": step,
                    "halt_reason": None,
                    "trace": step_traces,
                    "budget_metrics": ctx_mgr.step_metrics,
                    "compactions": ctx_mgr.compaction_count,
                    "input_tokens": total_in,
                    "cache_read_tokens": total_cache_read,
                    "cache_write_tokens": total_cache_write,
                    "output_tokens": total_out,
                    "latency": time.perf_counter() - start_time,
                    "cost": total_cost,
                    "cache_savings": total_cache_savings,
                }

            tool_result_blocks: list[dict[str, Any]] = []
            step_tools_summary: list[dict[str, Any]] = []

            for block in assistant_msg.get("content", []):
                if "toolUse" not in block:
                    continue
                tu = block["toolUse"]
                tu_id = tu["toolUseId"]
                tu_name = tu["name"]
                tu_input = tu.get("input", {}) if isinstance(tu.get("input", {}), dict) else {}

                canonical_args = json.dumps(tu_input, sort_keys=True)
                call_sig = (tu_name, canonical_args)

                permitted, perm_label, perm_reason = perm_engine.check(tu_name, tu_input)
                hook_mgr.pre_tool(step, tu_name, tu_input, perm_label, permitted)

                if not permitted:
                    status = "error"
                    result_payload = {
                        "error": f"Permission denied ({perm_label}): {perm_reason}",
                        "policy": perm_label,
                    }
                elif call_sig in seen_calls and tu_name not in {"read_scratchpad", "update_scratchpad", "read_tool_output", "run_python"}:
                    status = "error"
                    result_payload = {
                        "error": (
                            f"Duplicate tool call blocked: '{tu_name}' was already called with identical arguments "
                            f"{canonical_args}. Use the earlier result or scratchpad."
                        )
                    }
                else:
                    seen_calls.add(call_sig)
                    if ctx_mgr.is_local_context_tool(tu_name):
                        status, result_payload = ctx_mgr.execute_local_tool(tu_name, tu_input)
                    elif tu_name in harness_builtin_names:
                        status, raw_payload = await asyncio.to_thread(
                            _execute_harness_builtin, tu_name, tu_input, skill_registry
                        )
                        result_payload = (
                            ctx_mgr.apply_tool_result_hygiene(tu_name, raw_payload)
                            if status == "success"
                            else raw_payload
                        )
                    else:
                        status, raw_payload = await mcp_mgr.call_tool(tu_name, tu_input)
                        result_payload = (
                            ctx_mgr.apply_tool_result_hygiene(tu_name, raw_payload)
                            if status == "success"
                            else raw_payload
                        )

                hook_mgr.post_tool(step, tu_name, tu_input, status, result_payload)

                result_chars = len(json.dumps(result_payload, default=str))
                step_tools_summary.append(
                    {
                        "tool": tu_name,
                        "input": tu_input,
                        "permission": perm_label,
                        "status": status,
                        "result_chars": result_chars,
                    }
                )
                if trace:
                    print(
                        f"[Step {step}] {tu_name}({canonical_args}) [{perm_label}] -> {status} ({result_chars} chars) | "
                        f"{budget_tag} | ${total_cost:.6f}"
                    )

                tool_result_blocks.append(
                    {
                        "toolResult": {
                            "toolUseId": tu_id,
                            "content": [{"json": result_payload}],
                            "status": status,
                        }
                    }
                )

            step_traces.append({"step": step, "tools": step_tools_summary, "budget": row})
            messages.append({"role": "user", "content": tool_result_blocks})

            journal.append(
                "step_checkpoint",
                {
                    "step": step,
                    "messages": messages,
                    "loaded_tools": sorted(ctx_mgr._loaded_mcp_names),
                },
            )

            if total_cost >= max_cost_usd:
                halt_reason = f"Cost budget exceeded (${total_cost:.6f} >= ${max_cost_usd:.6f})"
                break
        else:
            halt_reason = f"Max steps reached ({max_steps} steps)"

        if trace:
            print(f"[HALTED] {halt_reason}\n")

        partial_summary, extra_usage = await asyncio.to_thread(
            _synthesize_partial_report,
            client,
            resolved_model_id,
            system_blocks,
            messages,
            ctx_mgr.build_tool_config(),
            halt_reason or "Stopped early",
        )
        total_in += extra_usage.get("inputTokens", 0)
        total_out += extra_usage.get("outputTokens", 0)
        total_cost += (extra_usage.get("inputTokens", 0) * 2.00 / 1_000_000) + (extra_usage.get("outputTokens", 0) * 10.00 / 1_000_000)

        return {
            "session_id": journal.session_id,
            "answer": f"[Agent Stopped: {halt_reason}]\n\n{partial_summary}",
            "steps": len(step_traces),
            "halt_reason": halt_reason,
            "trace": step_traces,
            "budget_metrics": ctx_mgr.step_metrics,
            "compactions": ctx_mgr.compaction_count,
            "input_tokens": total_in,
            "cache_read_tokens": total_cache_read,
            "cache_write_tokens": total_cache_write,
            "output_tokens": total_out,
            "latency": time.perf_counter() - start_time,
            "cost": total_cost,
            "cache_savings": total_cache_savings,
        }


def run_agent(
    goal: str = "",
    model_id: str | None = None,
    max_steps: int = 12,
    max_cost_usd: float = 0.25,
    timeout_seconds: float = 90.0,
    trace: bool = True,
    plan_first: bool = False,
    mcp_config: Path = DEFAULT_CONFIG_PATH,
    mcp_prompt: tuple[str, str, dict[str, str]] | None = None,
    tools_on_demand: bool = True,
    enable_compaction: bool = True,
    enable_hygiene: bool = True,
    enable_prompt_caching: bool = True,
    compaction_threshold_tokens: int = 3600,
    permission_mode: str = "ask-on-write",
    ask_callback=None,
    resume_session_id: str | None = None,
    session_id: str | None = None,
) -> dict[str, Any]:
    return asyncio.run(
        run_agent_async(
            goal=goal,
            model_id=model_id,
            max_steps=max_steps,
            max_cost_usd=max_cost_usd,
            timeout_seconds=timeout_seconds,
            trace=trace,
            plan_first=plan_first,
            mcp_config=mcp_config,
            mcp_prompt=mcp_prompt,
            tools_on_demand=tools_on_demand,
            enable_compaction=enable_compaction,
            enable_hygiene=enable_hygiene,
            enable_prompt_caching=enable_prompt_caching,
            compaction_threshold_tokens=compaction_threshold_tokens,
            permission_mode=permission_mode,
            ask_callback=ask_callback,
            resume_session_id=resume_session_id,
            session_id=session_id,
        )
    )
