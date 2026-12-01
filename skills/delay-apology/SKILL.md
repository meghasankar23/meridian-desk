---
name: delay-apology
description: Investigate a delayed customer order, check stock/restock ETAs and shipping policy, and draft a grounded apology email.
---
# Delay Apology Workflow

1. Call `get_order(order_id=...)` to verify the exact order status, delayed days, carrier, and line-item SKUs.
2. Call `check_stock(sku=...)` for any backordered item to confirm `qty_available` and `restock_eta`.
3. Call `search_policies(query="delayed order compensation shipping")` and cite the matching section inline (e.g. `[shipping.md#sec-2]`).
4. Check `read_customer_memory(customer_name=...)` for any preferred carrier or delivery notes.
5. Call `draft_email` addressed to the customer quoting the verified `order_id`, SKU, restock ETA, and policy citation.
