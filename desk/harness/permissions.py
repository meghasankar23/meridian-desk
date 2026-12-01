from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

WRITE_TOOLS = {
    "draft_email",
    "cancel_order",
    "refund",
    "write_file",
    "edit_file",
    "create_directory",
    "move_file",
    "write_customer_memory",
    "update_customer_memory",
}

HARNESS_ACTION_TOOL_SPECS: list[dict[str, Any]] = [
    {
        "toolSpec": {
            "name": "cancel_order",
            "description": "Cancel an existing customer order by order_id (requires human approval).",
            "inputSchema": {
                "json": {
                    "type": "object",
                    "properties": {
                        "order_id": {"type": "string", "description": "Order ID such as MS-10388"},
                        "reason": {"type": "string", "description": "Reason for cancellation"},
                    },
                    "required": ["order_id", "reason"],
                }
            },
        }
    },
    {
        "toolSpec": {
            "name": "refund",
            "description": "Issue a customer refund in INR (₹) for an order_id.",
            "inputSchema": {
                "json": {
                    "type": "object",
                    "properties": {
                        "order_id": {"type": "string", "description": "Order ID such as MS-10388"},
                        "amount": {"type": "number", "description": "Refund amount in INR (₹)"},
                        "reason": {"type": "string", "description": "Reason for refund"},
                    },
                    "required": ["order_id", "amount", "reason"],
                }
            },
        }
    },
]


@dataclass
class PermissionDecision:
    action: str  # "allow" | "ask" | "deny"
    reason: str


class PermissionEngine:
    """Per-tool policy engine (allow, ask, deny) with argument rules and read-only / ask-on-write / auto modes."""

    def __init__(
        self,
        mode: str = "ask-on-write",
        ask_callback: Callable[[str, dict[str, Any], str], bool] | None = None,
    ):
        if mode not in {"read-only", "ask-on-write", "auto"}:
            raise ValueError(f"Invalid permission mode: {mode}")
        self.mode = mode
        self.ask_callback = ask_callback or self._default_terminal_ask

    @staticmethod
    def _default_terminal_ask(tool_name: str, args: dict[str, Any], reason: str) -> bool:
        try:
            ans = input(f"\n[PERMISSION GATE] Allow '{tool_name}' with {args}? ({reason}) [y/N]: ").strip().lower()
            return ans in {"y", "yes"}
        except (EOFError, KeyboardInterrupt):
            return False

    def evaluate_base_policy(self, tool_name: str, args: dict[str, Any]) -> PermissionDecision:
        if tool_name == "refund":
            try:
                amount = float(args.get("amount", 0))
            except (TypeError, ValueError):
                amount = 0.0
            if amount > 10000:
                return PermissionDecision("deny", f"Refund of ₹{amount:,.2f} exceeds hard cap of ₹10,000.00.")
            return PermissionDecision("ask", f"Refund of ₹{amount:,.2f} requires human approval.")

        if tool_name == "cancel_order":
            return PermissionDecision("ask", f"Cancelling order {args.get('order_id', '?')} requires approval.")

        if tool_name in {"write_file", "edit_file", "move_file", "create_directory"}:
            return PermissionDecision("ask", f"Filesystem mutation '{tool_name}' requires approval.")

        if tool_name == "draft_email":
            return PermissionDecision("ask", "Creating an outbound customer email draft requires approval.")

        return PermissionDecision("allow", "Read-only or safe workspace tool.")

    def check(self, tool_name: str, args: dict[str, Any]) -> tuple[bool, str, str]:
        base = self.evaluate_base_policy(tool_name, args)

        if base.action == "deny":
            return False, "deny", base.reason

        if self.mode == "read-only" and (tool_name in WRITE_TOOLS or base.action == "ask"):
            return False, "deny", f"Blocked by 'read-only' mode ({tool_name} is a write/mutating action)."

        if base.action == "allow":
            return True, "allow", base.reason

        if self.mode == "auto":
            return True, "allow(auto)", f"Auto-approved in 'auto' mode: {base.reason}"

        approved = self.ask_callback(tool_name, args, base.reason)
        if approved:
            return True, "ask->approved", base.reason
        return False, "ask->denied", f"Human rejected '{tool_name}': {base.reason}"
