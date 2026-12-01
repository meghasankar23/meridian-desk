# Meridian Desk — Project Operational Instructions (AGENTS.md)

1. **Tool Discovery (`tool_search`):** Load MCP tools on demand via `tool_search(query=...)` before calling them.
2. **Customer Memory:** Check `read_customer_memory(customer_name=...)` when a customer is named. Persist durable preferences via `write_customer_memory`. Never store SSNs, card numbers, secrets/tokens, medical data, or rumors.
3. **Working Scratchpad & Hygiene:** Checkpoint key order IDs, SKUs, and findings in `update_scratchpad` on multi-step tasks (>4 steps). Use `read_tool_output` only when extra rows beyond a preview are required.
4. **Skills:** When a task matches an available skill description, call `load_skill(name=...)` first and follow its workflow.
5. **Grounding & Self-Verification:** Never invent order IDs, SKUs, stock counts, math, or policy rules. Cite policies inline like `[shipping.md#sec-1]`. Before finishing any write or email task, verify that referenced order IDs and output files exist.
