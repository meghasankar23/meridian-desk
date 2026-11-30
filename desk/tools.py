import ast
from datetime import datetime, timezone
import json
import operator
from pathlib import Path
import sqlite3
import time
from typing import Any
from desk.rag import retrieve_chunks

DB_PATH = Path("data/meridian.db")
TOOL_LOG_PATH = Path("logs/tool_calls.jsonl")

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


BEDROCK_TOOL_CONFIG: dict[str, Any] = {
    "tools": [
        {
            "toolSpec": {
                "name": "get_order",
                "description": (
                    "Look up live status, carrier tracking number, promised delivery date, delay days, "
                    "customer name, and line-item SKUs for a specific Meridian Supply Co. order ID "
                    "(for example, 'MS-10422'). Use this whenever the user asks about a specific order's "
                    "location, shipment status, or delay."
                ),
                "inputSchema": {
                    "json": {
                        "type": "object",
                        "properties": {
                            "order_id": {
                                "type": "string",
                                "description": "The Meridian order ID, e.g. 'MS-10422'.",
                            }
                        },
                        "required": ["order_id"],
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
                    "Use this whenever the user asks whether an item is in stock, available, or backordered."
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
                    "shipping & freight damage rules, bulk discount tiers, quote validity, and heavy equipment warranties). "
                    "Use this whenever a question requires company rules, discount percentages, deadlines, or policy citations."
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
    ]
}

_DISPATCH = {
    "check_stock": check_stock,
    "get_order": get_order,
    "search_catalog": search_catalog,
    "calculate": calculate,
    "search_policies": search_policies,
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
