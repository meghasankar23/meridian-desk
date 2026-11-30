import ast
from datetime import datetime, timezone
import json
import operator
from pathlib import Path
import re
import sqlite3
import time
from typing import Any
from desk.rag import retrieve_chunks

DB_PATH = Path("data/meridian.db")
TOOL_LOG_PATH = Path("logs/tool_calls.jsonl")
OUTBOX_DIR = Path("outbox")

# Safe AST operators for deterministic math (no eval())
_SAFE_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_SAFE_UNARY_OPS = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}


def _eval_ast_node(node: ast.AST) -> float | int:
    if isinstance(node, ast.Expression):
        return _eval_ast_node(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _SAFE_BIN_OPS:
        left = _eval_ast_node(node.left)
        right = _eval_ast_node(node.right)
        if isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod)) and right == 0:
            raise ValueError("Division by zero is not allowed.")
        return _SAFE_BIN_OPS[type(node.op)](left, right)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _SAFE_UNARY_OPS:
        return _SAFE_UNARY_OPS[type(node.op)](_eval_ast_node(node.operand))
    raise ValueError(f"Unsupported or unsafe expression element: {type(node).__name__}")


def calculate(expression: str) -> dict[str, Any]:
    """Safely evaluate a deterministic arithmetic expression without using eval()."""
    if not isinstance(expression, str) or not expression.strip():
        raise ValueError("'expression' must be a non-empty arithmetic string (e.g., '340 * 42.75 * 0.82').")
    cleaned = expression.strip().replace(",", "").replace("$", "").replace("₹", "")
    try:
        tree = ast.parse(cleaned, mode="eval")
        value = _eval_ast_node(tree)
    except SyntaxError as e:
        raise ValueError(f"Invalid arithmetic syntax in '{expression}': {e.msg}") from e

    rounded = round(float(value), 4)
    return {
        "expression": expression,
        "result": rounded,
        "formatted_usd": f"${rounded:,.2f}",
    }


def _connect_db() -> sqlite3.Connection:
    if not DB_PATH.exists():
        raise RuntimeError(f"Database not found at {DB_PATH}. Run 'python3 scripts/seed_db.py' first.")
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def check_stock(sku: str) -> dict[str, Any]:
    """Look up current warehouse stock quantity and restock ETA for a specific SKU."""
    if not isinstance(sku, str) or not sku.strip():
        raise ValueError("'sku' must be a non-empty string such as 'MS-VLV-0200'.")
    norm_sku = sku.strip().upper()

    with _connect_db() as conn:
        row = conn.execute(
            """
            SELECT sku, legacy_sku, name, category, unit, unit_price_usd, stock_qty, warehouse, restock_eta
            FROM catalog_inventory
            WHERE UPPER(sku) = ? OR UPPER(legacy_sku) = ?
            """,
            (norm_sku, norm_sku),
        ).fetchone()

    if not row:
        raise LookupError(f"SKU '{sku}' was not found in the Meridian inventory database.")

    qty = int(row["stock_qty"])
    return {
        "sku": row["sku"],
        "legacy_sku": row["legacy_sku"],
        "name": row["name"],
        "in_stock": qty > 0,
        "stock_qty": qty,
        "unit": row["unit"],
        "warehouse": row["warehouse"],
        "restock_eta": row["restock_eta"] or "In stock now",
    }


def get_order(order_id: str) -> dict[str, Any]:
    """Retrieve live order status, carrier tracking, delay days, and line items by order ID."""
    if not isinstance(order_id, str) or not order_id.strip():
        raise ValueError("'order_id' must be a non-empty string such as 'MS-10422'.")
    norm_id = order_id.strip().upper()

    with _connect_db() as conn:
        order = conn.execute(
            """
            SELECT order_id, customer_name, status, carrier, tracking_number,
                   order_date, promised_delivery_date, days_delayed, notes
            FROM orders
            WHERE UPPER(order_id) = ?
            """,
            (norm_id,),
        ).fetchone()

        if not order:
            raise LookupError(f"Order ID '{order_id}' does not exist in Meridian's order system.")

        item_rows = conn.execute(
            """
            SELECT oi.sku, ci.name, oi.qty, oi.unit_price_usd
            FROM order_items oi
            LEFT JOIN catalog_inventory ci ON oi.sku = ci.sku
            WHERE oi.order_id = ?
            """,
            (order["order_id"],),
        ).fetchall()

    items = [
        {
            "sku": r["sku"],
            "name": r["name"] or r["sku"],
            "qty": int(r["qty"]),
            "unit_price_usd": float(r["unit_price_usd"]),
        }
        for r in item_rows
    ]

    return {
        "order_id": order["order_id"],
        "customer_name": order["customer_name"],
        "status": order["status"],
        "carrier": order["carrier"],
        "tracking_number": order["tracking_number"],
        "order_date": order["order_date"],
        "promised_delivery_date": order["promised_delivery_date"],
        "days_delayed": int(order["days_delayed"]),
        "notes": order["notes"],
        "items": items,
    }


def search_orders(
    customer_name: str | None = None,
    status: str | None = None,
    min_days_delayed: int | None = None,
) -> dict[str, Any]:
    """Search customer orders by customer name, status, and/or minimum delay days, including line items."""
    sql = """
        SELECT order_id, customer_name, status, carrier, tracking_number,
               order_date, promised_delivery_date, days_delayed, notes
        FROM orders
        WHERE 1=1
    """
    params: list[Any] = []

    if customer_name is not None and str(customer_name).strip():
        sql += " AND LOWER(customer_name) LIKE LOWER(?)"
        params.append(f"%{str(customer_name).strip()}%")

    if status is not None and str(status).strip():
        sql += " AND LOWER(status) = LOWER(?)"
        params.append(str(status).strip())

    if min_days_delayed is not None:
        try:
            min_delay = int(min_days_delayed)
        except (TypeError, ValueError) as e:
            raise ValueError("'min_days_delayed' must be an integer.") from e
        sql += " AND days_delayed >= ?"
        params.append(min_delay)

    sql += " ORDER BY days_delayed DESC, order_id ASC"

    with _connect_db() as conn:
        order_rows = conn.execute(sql, params).fetchall()
        results: list[dict[str, Any]] = []
        for o in order_rows:
            item_rows = conn.execute(
                """
                SELECT oi.sku, ci.name, oi.qty, oi.unit_price_usd
                FROM order_items oi
                LEFT JOIN catalog_inventory ci ON oi.sku = ci.sku
                WHERE oi.order_id = ?
                """,
                (o["order_id"],),
            ).fetchall()
            results.append(
                {
                    "order_id": o["order_id"],
                    "customer_name": o["customer_name"],
                    "status": o["status"],
                    "carrier": o["carrier"],
                    "tracking_number": o["tracking_number"],
                    "order_date": o["order_date"],
                    "promised_delivery_date": o["promised_delivery_date"],
                    "days_delayed": int(o["days_delayed"]),
                    "notes": o["notes"],
                    "items": [
                        {
                            "sku": r["sku"],
                            "name": r["name"] or r["sku"],
                            "qty": int(r["qty"]),
                            "unit_price_usd": float(r["unit_price_usd"]),
                        }
                        for r in item_rows
                    ],
                }
            )

    return {
        "filters": {
            "customer_name": customer_name,
            "status": status,
            "min_days_delayed": min_days_delayed,
        },
        "count": len(results),
        "orders": results,
    }


def search_catalog(query: str, filters: dict[str, Any] | None = None) -> dict[str, Any]:
    """Search the product catalog by keyword/SKU with optional filters (category, max_price, in_stock_only)."""
    if not isinstance(query, str):
        raise ValueError("'query' must be a string.")
    if filters is not None and not isinstance(filters, dict):
        raise ValueError("'filters' must be a JSON object if provided.")

    filters = filters or {}
    sql = """
        SELECT sku, legacy_sku, name, category, unit, pressure_rating, unit_price_usd, stock_qty, warehouse, restock_eta
        FROM catalog_inventory
        WHERE 1=1
    """
    params: list[Any] = []

    q_clean = query.strip()
    if q_clean and q_clean != "*":
        like = f"%{q_clean}%"
        sql += " AND (sku LIKE ? OR legacy_sku LIKE ? OR name LIKE ? OR category LIKE ? OR pressure_rating LIKE ?)"
        params.extend([like, like, like, like, like])

    if "category" in filters and filters["category"]:
        sql += " AND LOWER(category) = LOWER(?)"
        params.append(str(filters["category"]).strip())

    if "max_price" in filters and filters["max_price"] is not None:
        try:
            max_p = float(filters["max_price"])
        except (TypeError, ValueError) as e:
            raise ValueError("'filters.max_price' must be a valid number.") from e
        sql += " AND unit_price_usd <= ?"
        params.append(max_p)

    if filters.get("in_stock_only") is True:
        sql += " AND stock_qty > 0"

    sql += " ORDER BY sku ASC"

    with _connect_db() as conn:
        rows = conn.execute(sql, params).fetchall()

    matches = [dict(r) for r in rows]
    return {
        "query": query,
        "filters_applied": filters,
        "count": len(matches),
        "products": matches,
    }


def search_policies(query: str) -> dict[str, Any]:
    """Search Meridian Supply Co. policy documents using Hybrid Search + Reranking."""
    if not isinstance(query, str) or not query.strip():
        raise ValueError("'query' must be a non-empty search question or phrase.")

    hits = retrieve_chunks(question=query.strip(), top_k=4)
    return {
        "query": query,
        "chunks": [
            {
                "id": h["id"],
                "effective_date": h["metadata"].get("effective_date", "unknown"),
                "section": h["metadata"].get("section", ""),
                "text": h["text"],
            }
            for h in hits
        ],
    }


def draft_email(to: str, subject: str, body: str) -> dict[str, Any]:
    """Save a drafted customer email to outbox/ without sending anything externally."""
    if not isinstance(to, str) or not to.strip():
        raise ValueError("'to' must be a non-empty recipient name or email address.")
    if not isinstance(subject, str) or not subject.strip():
        raise ValueError("'subject' must be a non-empty subject line.")
    if not isinstance(body, str) or not body.strip():
        raise ValueError("'body' must be a non-empty email body.")

    OUTBOX_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    slug = re.sub(r"[^a-zA-Z0-9]+", "_", subject.strip().lower()).strip("_")[:40] or "draft"
    filename = f"{ts}_{slug}.md"
    file_path = OUTBOX_DIR / filename

    content = (
        f"To: {to.strip()}\n"
        f"Subject: {subject.strip()}\n"
        f"Created-UTC: {ts}\n"
        f"Status: DRAFT (NOT SENT)\n"
        f"---\n\n"
        f"{body.strip()}\n"
    )
    file_path.write_text(content, encoding="utf-8")

    return {
        "status": "draft_saved",
        "sent": False,
        "file_path": str(file_path),
        "to": to.strip(),
        "subject": subject.strip(),
        "body_chars": len(body.strip()),
    }



def manage_todo(items: list[dict[str, Any]]) -> dict[str, Any]:
    """Create or update an ordered task checklist to plan multi-step execution before acting."""
    if not isinstance(items, list) or not items:
        raise ValueError("'items' must be a non-empty list of {'task': str, 'status': 'pending'|'done'} objects.")
    normalized = []
    for idx, item in enumerate(items, start=1):
        if not isinstance(item, dict) or "task" not in item:
            raise ValueError(f"Item {idx} must be an object with 'task' and 'status'.")
        status = str(item.get("status", "pending")).lower()
        if status not in {"pending", "in_progress", "done"}:
            status = "pending"
        normalized.append({"step": idx, "task": str(item["task"]), "status": status})
    done_count = sum(1 for x in normalized if x["status"] == "done")
    return {
        "total_tasks": len(normalized),
        "completed": done_count,
        "remaining": len(normalized) - done_count,
        "checklist": normalized,
    }


BEDROCK_TOOL_CONFIG: dict[str, Any] = {
    "tools": [
        {
            "toolSpec": {
                "name": "manage_todo",
                "description": (
                    "Create or update a structured step-by-step checklist (todo list) of subtasks before executing "
                    "complex multi-step requests, and mark items 'done' as you progress."
                ),
                "inputSchema": {
                    "json": {
                        "type": "object",
                        "properties": {
                            "items": {
                                "type": "array",
                                "description": "Ordered list of subtasks with 'task' and 'status' ('pending', 'in_progress', or 'done').",
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "task": {"type": "string"},
                                        "status": {"type": "string"},
                                    },
                                    "required": ["task", "status"],
                                },
                            }
                        },
                        "required": ["items"],
                    }
                },
            }
        },
        {
            "toolSpec": {
                "name": "get_order",
                "description": (
                    "Look up live status, carrier tracking number, promised delivery date, delay days, "
                    "customer name, and line-item SKUs for one specific Meridian Supply Co. order ID "
                    "(for example, 'MS-10422'). Use this when you already know the exact order ID."
                ),
                "inputSchema": {
                    "json": {
                        "type": "object",
                        "properties": {
                            "order_id": {
                                "type": "string",
                                "description": "The exact Meridian order ID, e.g. 'MS-10422'.",
                            }
                        },
                        "required": ["order_id"],
                    }
                },
            }
        },
        {
            "toolSpec": {
                "name": "search_orders",
                "description": (
                    "Search and list customer orders filtered by customer_name, order status, and/or minimum delay days "
                    "(min_days_delayed). Returns matching orders along with their line-item SKUs and quantities. "
                    "Use this whenever searching by customer name (e.g., 'Apex Industries') or finding delayed orders."
                ),
                "inputSchema": {
                    "json": {
                        "type": "object",
                        "properties": {
                            "customer_name": {
                                "type": "string",
                                "description": "Customer company name or partial match, e.g. 'Apex Industries'.",
                            },
                            "status": {
                                "type": "string",
                                "description": "Optional order status such as 'delayed_backorder', 'in_transit', or 'delivered'.",
                            },
                            "min_days_delayed": {
                                "type": "integer",
                                "description": "Minimum number of days delayed (inclusive). For 'more than 5 days', pass 6.",
                            },
                        },
                    }
                },
            }
        },
        {
            "toolSpec": {
                "name": "check_stock",
                "description": (
                    "Check real-time warehouse inventory quantity, warehouse location, and restock ETA "
                    "for an exact product SKU (e.g. 'MS-VLV-0200' or legacy code 'VLV-200'). "
                    "Use this whenever checking whether an item is currently in stock or when it will restock."
                ),
                "inputSchema": {
                    "json": {
                        "type": "object",
                        "properties": {
                            "sku": {
                                "type": "string",
                                "description": "Exact product SKU or legacy SKU code, e.g. 'MS-VLV-0200'.",
                            }
                        },
                        "required": ["sku"],
                    }
                },
            }
        },
        {
            "toolSpec": {
                "name": "search_catalog",
                "description": (
                    "Search Meridian's live product catalog by keyword, product type, pressure rating, or SKU, "
                    "with optional structured filters (category, max_price, in_stock_only). "
                    "Use this to find matching products, list prices, units, or filter catalog items."
                ),
                "inputSchema": {
                    "json": {
                        "type": "object",
                        "properties": {
                            "query": {
                                "type": "string",
                                "description": "Keyword, SKU, or product description (use '*' to list all with filters).",
                            },
                            "filters": {
                                "type": "object",
                                "description": "Optional filters to narrow catalog results.",
                                "properties": {
                                    "category": {
                                        "type": "string",
                                        "description": "Category name such as 'valves', 'fittings', 'pumps', 'gaskets', 'lubricants'.",
                                    },
                                    "max_price": {
                                        "type": "number",
                                        "description": "Maximum unit price in USD.",
                                    },
                                    "in_stock_only": {
                                        "type": "boolean",
                                        "description": "If true, return only SKUs with stock_qty > 0.",
                                    },
                                },
                            },
                        },
                        "required": ["query"],
                    }
                },
            }
        },
        {
            "toolSpec": {
                "name": "calculate",
                "description": (
                    "Perform exact, deterministic arithmetic calculations (totals, bulk discounts, taxes, unit conversions). "
                    "ALWAYS use this tool instead of doing mental math whenever numbers need to be multiplied, "
                    "discounted, summed, or divided."
                ),
                "inputSchema": {
                    "json": {
                        "type": "object",
                        "properties": {
                            "expression": {
                                "type": "string",
                                "description": "Standard arithmetic expression using +, -, *, /, **, and parentheses, e.g. '340 * 42.75 * 0.82'.",
                            }
                        },
                        "required": ["expression"],
                    }
                },
            }
        },
        {
            "toolSpec": {
                "name": "search_policies",
                "description": (
                    "Search Meridian Supply Co.'s official policy documents (returns, restocking fees, "
                    "shipping & freight damage rules, backorder/delay clauses, bulk discount tiers, and heavy equipment warranties). "
                    "Use this whenever a question requires company rules, deadlines, or policy citations. You may call it multiple times with refined queries."
                ),
                "inputSchema": {
                    "json": {
                        "type": "object",
                        "properties": {
                            "query": {
                                "type": "string",
                                "description": "Focused search query describing the policy rule needed.",
                            }
                        },
                        "required": ["query"],
                    }
                },
            }
        },
        {
            "toolSpec": {
                "name": "draft_email",
                "description": (
                    "Save a drafted email to the local outbox/ folder for human review without sending anything. "
                    "Use this whenever asked to draft, prepare, or write an email or customer apology."
                ),
                "inputSchema": {
                    "json": {
                        "type": "object",
                        "properties": {
                            "to": {
                                "type": "string",
                                "description": "Recipient email address or customer contact name.",
                            },
                            "subject": {
                                "type": "string",
                                "description": "Clear, specific email subject line.",
                            },
                            "body": {
                                "type": "string",
                                "description": "Complete formatted email body including order details, stock status, and policy citations.",
                            },
                        },
                        "required": ["to", "subject", "body"],
                    }
                },
            }
        },
    ]
}

_DISPATCH = {
    "check_stock": check_stock,
    "get_order": get_order,
    "search_orders": search_orders,
    "search_catalog": search_catalog,
    "calculate": calculate,
    "search_policies": search_policies,
    "draft_email": draft_email,
    "manage_todo": manage_todo,
}


def _log_tool_call(
    tool_name: str,
    tool_input: dict[str, Any],
    status: str,
    result_payload: dict[str, Any],
    latency_ms: float,
) -> None:
    TOOL_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "tool": tool_name,
        "input": tool_input,
        "status": status,
        "latency_ms": round(latency_ms, 2),
        "output_preview": str(result_payload)[:300],
    }
    with TOOL_LOG_PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")


def execute_tool(tool_name: str, tool_input: Any) -> tuple[str, dict[str, Any]]:
    """
    Validate arguments, execute the requested tool, log every call, and return
    (status, payload) where status is 'success' or 'error' (never raises).
    """
    start = time.perf_counter()
    if not isinstance(tool_input, dict):
        err_payload = {"error": f"Invalid tool input type: expected JSON object, got {type(tool_input).__name__}"}
        _log_tool_call(tool_name, {"raw": str(tool_input)}, "error", err_payload, (time.perf_counter() - start) * 1000)
        return "error", err_payload

    fn = _DISPATCH.get(tool_name)
    if fn is None:
        err_payload = {"error": f"Unknown tool '{tool_name}'. Available tools: {list(_DISPATCH.keys())}"}
        _log_tool_call(tool_name, tool_input, "error", err_payload, (time.perf_counter() - start) * 1000)
        return "error", err_payload

    try:
        output = fn(**tool_input)
        latency_ms = (time.perf_counter() - start) * 1000
        _log_tool_call(tool_name, tool_input, "success", output, latency_ms)
        return "success", output
    except TypeError as e:
        latency_ms = (time.perf_counter() - start) * 1000
        err_payload = {"error": f"Invalid arguments for '{tool_name}': {e}"}
        _log_tool_call(tool_name, tool_input, "error", err_payload, latency_ms)
        return "error", err_payload
    except (ValueError, LookupError, RuntimeError) as e:
        latency_ms = (time.perf_counter() - start) * 1000
        err_payload = {"error": str(e)}
        _log_tool_call(tool_name, tool_input, "error", err_payload, latency_ms)
        return "error", err_payload
    except Exception as e:
        latency_ms = (time.perf_counter() - start) * 1000
        err_payload = {"error": f"Unexpected tool failure in '{tool_name}': {e}"}
        _log_tool_call(tool_name, tool_input, "error", err_payload, latency_ms)
        return "error", err_payload
