---
name: monthly-order-report
description: Generate a monthly operations summary of orders, delayed shipments, and revenue breakdown using Python in the workspace sandbox.
---
# Monthly Order Report Workflow

1. Call `search_orders({})` to retrieve all current orders (if truncated to a file handle, read or process via `run_python`).
2. Use `run_python` in `/workspace` to aggregate total order count, delayed vs. on-time counts, and total order value.
3. Write the formatted Markdown report to `workspace/monthly_order_report.md` and verify the file exists before finishing.
