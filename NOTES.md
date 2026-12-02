# Meridian Desk — Engineering Notes

## Challenge 1: One Call (`ch01`)

### Break It Experiments
1. **No memory between calls:**
   - Ran `desk ask "my name is ravi."` followed by `desk ask "what is my name?"`.
   - **Result:** Desk replied *"I don't have your name. Nothing in our conversation tells me who you are..."* Each CLI invocation sends a fresh single-turn `messages` array with zero persisted state.
2. **Blank-screen latency & output truncation on long answers:**
   - Ran `desk ask "Write a comprehensive guide on industrial warehouse safety, OSHA compliance, and B2B hazardous materials shipping."`
   - **Result:** Stared at a blank terminal for **10.14s** (`103 in / 1024 out`, `$0.010446`), and the output printed blank lines because `global.anthropic.claude-sonnet-5-5` consumed the entire `1024` token budget in reasoning/thinking blocks before emitting a text block.
3. **Missing domain knowledge (policy lookup):**
   - Ran `desk ask "What is Meridian's return window for opened items?"`
   - **Result:** Desk refused to guess and stated it didn't have Meridian's return policy, telling the user to check order paperwork or contact support.

### Stretch Notes (`--temperature`)
- Passing `--temperature 0` to `global.anthropic.claude-sonnet-5-5` failed immediately (without retrying) with `ValidationException: 'temperature' is deprecated for this model`.

### Outcomes of challenge 1

- The llm forgets because it does not have a memory about our previous chats.
- We wait for a long time if we entered very long input messages. As it reads the entire message and processes it.

## Challenge 2: Conversation (`ch02`)

### Outcomes ("Done When")
1. **Multi-turn memory via history resending:** Built `desk chat` to store the full `messages` array in memory and resend it on every turn. Follow-up questions resolved prior context accurately, confirmed by per-turn input tokens growing on every turn (`109` -> `190` -> `342` in).
2. **Live token streaming:** Replaced blocking `converse` calls with `converse_stream`, printing text deltas immediately (`flush=True`) and reading token counts from the final `metadata` event.
3. **Session persistence & safety:** Implemented `/reset`, `/save <name>`, and `/load <name>` (stored as JSON in `sessions/`), plus a sliding-window trimmer (`MAX_HISTORY_TOKENS = 6000`) that drops oldest user/assistant pairs while keeping the system prompt and first exchange pinned.

### Break It Experiments
1. **Unstructured email extraction (3 runs):**
   - Pasted 5 customer order emails across 3 separate sessions (`/reset` between runs).
   - **Result:** None of the outputs were valid JSON (`json.loads()` fails with `JSONDecodeError`). Across runs, the markdown layout drifted unpredictably:
     - Run 1 used columns `Line | SKU | Description | Qty | UoM` and placed `PO #8841` in the heading.
     - Run 2 renamed `UoM` to `UOM`, moved `PO number` into a separate bold line, and changed missing-unit wording from `"presumably each"` to `"count implied"`.
     - Run 3 swapped column positions completely (`Line | Description | SKU | Qty | UOM`), breaking any positional parser.
   - **Takeaway for Challenge 3:** Free-form text cannot be trusted by downstream software; extraction requires enforced JSON schemas.
2. **40-turn conversation & token growth:**
   - Simulated 40 turns with `WH-409` and `4 PM` dock closing stated in turns 2–3, followed by 36 single-number turns.
   - **Result:** Per-turn input tokens grew linearly (`128` -> `1,409` in/turn), consuming `36,821` total input tokens (`$0.082782`). Because total history stayed under the `6,000`-token sliding window, Turn 40 still recalled `WH-409` and `4 PM`—demonstrating the core trade-off between paying $O(N^2)$ input token costs versus losing early non-pinned facts once `trim_history` drops older turns (revisited in Challenge 9).


## Challenge 3: Structured Outputs (`ch03`)

### Outcomes ("Done When")
1. **Strict `OrderRequest` schema (`desk/schemas.py`):** Defined Pydantic models (`OrderRequest` and `LineItem`) with typed fields (`customer`, `primary_intent`, `secondary_intents`, `line_items`, `requested_date`, `urgency`, `confidence`) and deduplicated multi-intent handling.
2. **Constrained JSON Schema extraction + 2-attempt auto-repair (`desk/extractor.py`):** Used Bedrock `converse` `outputConfig.textFormat` (`type="json_schema"`) after stripping unsupported numeric bounds (`exclusiveMinimum`/`minimum`/`maximum`) and enforcing `additionalProperties: false`, while keeping local Pydantic validation + a 2-attempt error-feedback repair loop and `needs_review.jsonl` fallback.
3. **Batch extraction (`desk extract`):** Processed all 30 emails in `data/emails.jsonl` -> **30/30 valid JSON** (`0` in `needs_review.jsonl`, `0` repairs needed) in `77.59s` for `$0.131350` (`$0.004378`/email).
4. **One-command accuracy evaluation (`desk eval`):** Evaluated against 15 hand-labeled records in `data/ground_truth.jsonl`:
   - `customer`: 15/15 (100.0%)
   - `primary_intent`: 14/15 (93.3%) — `email_08` flipped primary vs. secondary intent (`order` vs `status`)
   - `all_intents_set`: 15/15 (100.0%)
   - `line_items`: 15/15 (100.0%)
   - `requested_date`: 13/15 (86.7%) — surface phrasing variance (`"ASAP"` vs `"tomorrow morning"`, `"anytime next week"` vs `"next week"`)
   - `urgency`: 15/15 (100.0%)
   - **Overall:** **87/90 (96.7%)**

### Break It Experiments
1. **Unresolved word-only products vs. `data/catalog.csv`:**
   - Out of **45 extracted line items**, **0** had hallucinated SKUs (thanks to the explicit `"Never guess a SKU"` schema rule), while **26/45 items (57.8%)** described products in words (`"2-inch brass ball valves"`, `"high-vis safety vests"`) and remained `sku: null`. Structured extraction alone cannot resolve natural-language product names to catalog SKUs without catalog search/tool use (Challenges 4–5).
2. **Unsourced policy question in `desk chat`:**
   - Asked about Meridian's hydraulic equipment restocking fee and damaged-freight claim window. Desk declined to invent numbers, but offered generic industry advice without citing any Meridian policy documents—motivating RAG over Meridian's policy docs in Challenge 4.
## Challenge 4: Naive RAG (`desk ingest` & `desk ask --debug`)
- **Setup:** Used ChromaDB (`.chroma_db/`) with local embeddings and `global.anthropic.claude-sonnet-5-5` for cited answers.
- **Idempotency:** Repeated `desk ingest` runs always keep the exact same 5 chunks with zero duplicates.
- **Honest Retrieval Score (6.5 / 10):**
  - Found the right chunk 5/5 times (100%), largely because top-4 pulls 4 out of 5 total chunks.
  - Only 7 out of 20 retrieved chunks (35%) were actually needed; 13 were noise.
  - Exact SKU code (`MS-VLV-0200`) scored much lower similarity (`0.4151`) than plain-English questions (`0.6619`).
- **Break-It Findings:**
  - Surfaced policy conflicts cleanly (`5 business days` in `returns.md` vs `7 calendar days` in `shipping.md`).
  - Vague follow-ups (`"for bulk?"`) are searched without previous chat context, and storing 4 full chunks per chat turn bloats token usage quickly.

## Challenge 5: Advanced RAG, Measured (`desk/rag.py` & `desk/rag_eval.py`)
- **Evaluation Harness (`data/golden_rag.jsonl`):** Built 40 golden questions mapped to exact source files and section headings across 21 structure-aware chunks, measuring Recall@5, MRR, and LLM-judged Faithfulness (plus manual spot-checks on Q19 and Q24).
- **Ablation Table:**
  | Step | Configuration | Recall@5 | MRR | Faithfulness |
  | :--- | :--- | :---: | :---: | :---: |
  | 0 | Naive RAG Baseline (Ch 04) | 0.975 | 0.835 | 1.000 |
  | 1 | + Structure-Aware Chunking | 1.000 | 0.908 | 1.000 |
  | 2 | + Hybrid Search (BM25 + Dense RRF) | 1.000 | 0.938 | 0.900 |
  | 3 | + Reranking (20 -> 5) | 1.000 | 1.000 | 0.900 |
  | 4 | + Metadata Date Preference | 1.000 | 1.000 | 0.900 |
- **Key Improvements Verified:**
  - Structure-aware chunking kept Markdown tables intact and prepended `[Document | Section | Effective Date]`, fixing Q30 (`Recall@5` `0.975 -> 1.000`).
  - Hybrid Search (Okapi BM25 + ChromaDB cosine similarity via RRF) + Cross-chunk LLM Reranking (`20 -> 5`) pushed `MRR` to `1.000`.
  - Metadata `effective_date` preference resolved the damaged-freight conflict (`7 calendar days` in Nov 2025 `shipping.md#sec-5` superseding `5 business days` in Mar 2024 `returns.md#sec-4`).
  - Multi-turn query rewriting (`rewrite_followup_query`) + storing clean user messages in `desk chat --rag` resolved vague follow-ups (`"for bulk?"`) and kept input tokens flat (`2,249 -> 2,271`).
- **Break-It Findings (Boundary of Static RAG):**
  - Live order tracking (`MS-10422`), deterministic quote math (`340 units` = `18%` tier, `₹1,875` unverified currency), and order cancellation cannot be handled by static document retrieval—motivating Tool Use / Agents in Challenge 6.

## Challenge 6: Tool Calling (`desk/tools.py`, `desk/agent_tools.py`, `scripts/seed_db.py`)
- **Live SQLite Database (`data/meridian.db`):** Seeded `catalog_inventory`, `orders`, and `order_items` tables with live tracking (`MS-10422`), delayed Apex Industries orders (`MS-10388`, `MS-10395`), and SKU inventory/restock ETAs.
- **5 JSON-Schema Tools (`desk/tools.py`):**
  1. `get_order(order_id)`: Queries live order status, carrier tracking, delay days, and line items.
  2. `check_stock(sku)`: Checks warehouse quantity, location, and restock ETA.
  3. `search_catalog(query, filters)`: Searches SKUs/descriptions with optional `category`, `max_price`, and `in_stock_only` filters.
  4. `calculate(expression)`: Safe AST-based arithmetic evaluator (no `eval()`).
  5. `search_policies(query)`: Wraps Challenge 5's Hybrid + Rerank retriever.
- **Reliability & Observability:**
  - Every tool call is validated, wrapped in structured `status="error"` handling (verified with unknown order `MS-99999`), and logged to `logs/tool_calls.jsonl`.
  - Parallel tool calls in a single round verified (`3` `calculate` calls executed simultaneously in one round; `search_policies` + `search_catalog` executed simultaneously).
- **Break-It Findings (Single-Round Limit):**
  - Multi-step dependent workflows ("For every Apex Industries order delayed > 5 days, check stock and draft an apology quoting the policy clause") require sequential rounds where Round N+1 depends on Round N's output—motivating a full multi-step agent loop (`while stop_reason == "tool_use"`) in Challenge 7.

## Challenge 7: The Agent Loop, From Scratch (`desk/agent.py` & `desk/tools.py`)
- **Pure-Python Multi-Step Agent Loop (`desk/agent.py`):** Built a ~160-line autonomous `while` loop without external agent frameworks. Calls Bedrock `converse()`, executes 1..N parallel tool calls per turn, appends `toolResult` blocks, and loops until `stopReason == "end_turn"`.
- **4 Guardrails / Stop Conditions:**
  1. `max_steps` (default `8`)
  2. `max_cost_usd` budget ceiling (default `$0.10`, verified with `--max-cost 0.015` halting cleanly and summarizing partial progress)
  3. Wall-clock `timeout_seconds` (default `45.0s`)
  4. Duplicate `(tool_name, args)` loop detector blocking identical repeated tool calls
- **New Tools & Agentic RAG:**
  - `search_orders(customer_name, status, min_days_delayed)`: Queries SQLite orders + line items dynamically.
  - `draft_email(to, subject, body)`: Safe write tool saving timestamped Markdown drafts to `outbox/` (`Status: DRAFT (NOT SENT)`).
  - `search_policies(query)`: Used agentically inside the loop with query refinement (capped at 2 policy searches per run).
- **STRETCH Benchmark (`manage_todo` Planning Tool vs. Direct Execution on Apex Industries Task):**
  | Mode | Steps | Input Tokens | Output Tokens | Latency | Cost |
  | :--- | :---: | :---: | :---: | :---: | :---: |
  | Without `--plan` | 5 | 27,103 | 2,045 | 25.41s | $0.074656 |
  | With `--plan` (`manage_todo`) | 6 | 33,744 | 2,309 | 30.25s | $0.090578 |
- **Break-It Takeaway ($M \times N$ Glue Problem):**
  - Sharing Desk's tools with a teammate's IDE or connecting 5 agents across 10 external systems requires $5 \times 10 = 50$ bespoke integrations without a standard protocol—motivating MCP in Challenge 8.

## Challenge 8: Model Context Protocol (`mcp_server/meridian_ops.py` & `desk/mcp_client.py`)
- **MCP Server (`mcp_server/meridian_ops.py`, MCP SDK v2.3.0):**
  - Exposes all 7 Meridian tools with `ToolAnnotations` (`readOnlyHint`, `destructiveHint`, `idempotentHint`) and `structuredContent`.
  - Exposes policy documents as MCP Resources (`policy://shipping.md`, `policy://returns.md`, `policy://pricing_and_catalog.md`, `policy://warranty_and_equipment.md`).
  - Exposes reusable workflow prompt `delay-apology(customer_name, order_id)`.
  - Supports both `stdio` and stateless `2026-07-28` Streamable HTTP (`POST /mcp`) with `Origin` validation and Bearer token scope enforcement (`401` unauthenticated, `403` when `read` token calls write tool `draft_email`, `200` with `admin` token).
- **Pure MCP Client (`desk/mcp_client.py`, `desk/agent.py`, `mcp_servers.json`):**
  - Removed all direct `desk.tools` imports from `desk/agent.py` (zero hard-coded business tools).
  - Connected both `meridian-ops` (7 tools) and third-party `@modelcontextprotocol/server-filesystem` (`mcp-server-filesystem`, 14 tools) for 21 dynamically discovered tools.
  - Verified off-the-shelf client config (`claude_desktop_config.example.json`).
- **STRETCH (Stateless Round-Robin Load Balancing):**
  - Verified alternating requests across `meridian-ops-A` (`:8765`) and `meridian-ops-B` (`:8766`) behind a round-robin proxy (`:8760`) with zero session stickiness.
- **Break-It Takeaways (Setting Up Challenge 9):**
  - Connecting 5 servers (55 tools) consumes ~5,000–9,500+ input tokens on every step before the user even speaks.
  - Multi-step raw JSON tool results accumulate rapidly in `messages` (47,728 input tokens over 6 steps in the Apex + filesystem run).
  - Restarting the CLI wipes all conversational state—motivating persistent memory in Challenge 9.

---

## Challenge 9 — Context Engineering & Memory

### What Was Built
- `desk/context_manager.py` (`ContextEngineeringManager`):
  - **4-Bucket Budget Meter:** Tracks per-step estimated tokens across `system`, `tool_defs`, `history`, and `tool_results`, plus Bedrock billed input/output and prompt-cache tokens.
  - **Tools on Demand (`tool_search`):** Keeps all 21 MCP schemas in a local catalog (`_mcp_catalog`) and loads matching schemas dynamically (722 initial tool tokens vs. 7,740+ eager).
  - **Tool-Result Hygiene (`apply_tool_result_hygiene` + `read_tool_output`):** Spills outputs >1,100 chars to `workspace/tool_outputs/` and leaves a compact summary + preview + file handle in `messages[]`.
  - **Working Scratchpad (`workspace/notes.md`):** `update_scratchpad` / `read_scratchpad` persist verified IDs and findings across compactions.
  - **Rolling Compaction (`maybe_compact`):** Summarizes middle turns via Bedrock when history crosses threshold, deletes stale raw `toolResult` blocks, keeps `messages[0]` (original goal) pinned, re-injects `workspace/notes.md`, and preserves `toolUse`/`toolResult` message boundaries.
  - **Prompt Caching (`cachePoint`):** Caches static system + tool prefix at a 90% input token discount.
- `desk/memory.py` (`data/customer_memory.json` + `data/memory_audit.jsonl`):
  - Per-customer long-term memory retrieved on demand (`read_customer_memory`, `write_customer_memory`, `update_customer_memory`).
  - Regex **Never-Store Policy** blocking SSNs/Tax IDs, payment cards, secrets/tokens, medical data, and unverified rumors, with append-only JSONL audit logging.

### Key Benchmark & Verification Results
- **Cross-Session Memory:** Saved Apex Industries' courier preference (`mem_001`: XPO Logistics + liftgate) while blocking SSN `123-45-6789` in Session 1; retrieved `mem_001` in a brand-new Session 2 CLI process in 2 steps for `$0.003978` (`cache_rd=1637`).
- **52-Step Long-Horizon Audit (`compaction_threshold=2200`):**
  - Triggered **5 rolling compactions** (Steps 16, 20, 30, 36, 41), keeping per-step billed tokens flat (`2,665` at Step 10 -> `2,919` at Step 20 -> `2,514` at Step 41 -> `3,427` at Step 50 vs. ~18,255/step uncompacted).
  - **Before vs. After Cost (52 steps):** `$1.2614` (Ch 8 eager/uncompacted) -> **`$0.4426`** (Ch 9 context-engineered) — **65% cost reduction**, including `109,872` cache-read tokens saving `$0.1978`.

### Break It Takeaways (Motivating Challenge 10)
1. **No Human Approval Gate:** Telling Desk *"Clean up the test orders"* caused it to immediately search for `delete`/`cancel`/`purge` tools without asking confirmation.
2. **No Code Execution Sandbox:** Asking to analyze `catalog.csv` via Python failed because no sandboxed code runner is attached and `mcp-server-filesystem` restricts reads to `./outbox` and `./policies`.
3. **No Crash `--resume`:** Killing the process with `SIGKILL` (`-9`) at Step 25 wiped RAM while leaving `workspace/notes.md` (`1,715` bytes) on disk, which `reset_scratchpad()` overwrites on the next run.
4. **System Prompt Accretion:** `AGENT_SYSTEM_PROMPT` grew to 6 dense lines (1,040 chars), proving behavioral safety must be enforced in code rather than longer prompts.

---

## Challenge 10 — Agent Harness

### What Was Built
- `AGENTS.md`: Project-level operational rules, hard safety caps, and citation standards loaded automatically at startup alongside a lean core system prompt (`395` system tokens).
- `desk/harness/permissions.py` (`PermissionEngine`):
  - Per-tool + argument-level gatekeeper (`allow` / `ask` / `deny`) supporting `--mode read-only | ask-on-write | auto`.
  - Enforces a hard `deny` cap blocking `refund > ₹10,000` regardless of permission mode (`--mode auto` included).
- `desk/harness/hooks.py` (`HookManager`):
  - `pre_tool` and `post_tool` lifecycle hooks recording every permission decision, argument payload, and execution status to `data/harness_audit.jsonl`.
  - `on_stop_verify` hook verifying every cited `MS-XXXXX` order ID against `data/meridian.db` before allowing `FINISH`.
- `desk/harness/sandbox.py` (`execute_in_sandbox` / `run_python`):
  - Executes Python code inside an ephemeral `--network none` Docker container (`python:3.11-slim`, `--rm`) bind-mounted exclusively to `/workspace`.
- `desk/harness/skills.py` (`SkillRegistry` + `skills/`):
  - Progressive-disclosure `SKILL.md` workflow folders (`skills/delay-apology`, `skills/monthly-order-report`) indexed via 1-line summaries at startup and loaded on demand via `load_skill`.
  - Zero-code extensibility: adding or removing a skill folder updates capabilities immediately without modifying Python code.
- `desk/harness/sessions.py` (`SessionJournal`):
  - Append-only JSONL step checkpoints (`data/sessions/<session_id>.jsonl`) enabling crash recovery from `last_step + 1` via `desk agent --resume <session_id>`.

### Key Benchmark & Verification Results
- **Skill + Human Permission Gate (`delay-apology` in `--mode ask-on-write`):** Loaded `delay-apology` via `load_skill`, ran read tools (`get_order`, `check_stock`, `search_policies`, `read_customer_memory`), paused at `[PERMISSION GATE]` for `draft_email` (`ask->approved`), and passed `on_stop_verify` on `MS-10388` in 6 steps (`$0.075026`).
- **Docker Sandbox Isolation (`run_python`):** Confirmed `backend='docker'`, `cwd='/workspace'`, `can_read_home=False` (host `.env` unreachable), and `internet=BLOCKED -> URLError` (`--network none`).
- **Crash Recovery (`--resume`):** Interrupted `sess_20261201_110011_33f4a0` twice mid-run (`Ctrl+C`), resumed at Step 3 and then Step 5, and completed cleanly (`FINISH (verified)` in 4.50s, `$0.015969` total) without repeating earlier tool calls.
- **Done-When Checks Verified:**
  - `cancel_order` rejected at `[PERMISSION GATE]` (`[y/N]: n` -> `ask->denied`).
  - `refund(amount=15000)` blocked by hard `deny` even in `--mode auto`.
  - Moving `skills/monthly-order-report` removed the capability immediately with zero Python changes.

### Break It Takeaways (Motivating Next Challenge)
1. **Blocking Terminal `ask` vs. Async Manager Approval:** When policy requires manager approval (e.g., `refund > ₹5,000`) and the manager replies the next day, `PermissionEngine`'s synchronous `input("[y/N]")` blocks the OS thread and holds memory/connections open indefinitely instead of checkpointing a `pending_approval` state and exiting cleanly until `--resume --approve`.
2. **Non-Deterministic Tool Ordering Across Repeated Runs:** Running the same ₹7,500 goodwill refund + confirmation email prompt multiple times produced **2 distinct execution paths across 5 runs** (varying policy search counts and step budgets), demonstrating that prompt rules alone cannot guarantee deterministic step ordering (e.g., preventing `draft_email` before `refund` succeeds) without stateful precondition checks or workflow orchestration.

---

## Challenge 11 — Durable Workflows with a Human in the Loop

### What Was Built
- `desk/workflow/store.py` (`WorkflowStore`, `run_with_retry`, `format_timeline`):
  - Durable SQLite persistence (`data/workflows.db`) across three tables: `workflow_runs` (checkpointed step & JSON state), `workflow_transitions` (append-only state-transition audit log), and `idempotency_ledger` (at-most-once side-effect receipts).
  - Exponential-backoff per-step retry wrapper (`run_with_retry`) logging `STEP_RETRY` events, plus `escalate_stale_approvals` for 24-hour SLA escalation.
- `desk/workflow/refund_graph.py` (Deterministic 7-Step Refund Workflow):
  - **Prompt Chaining:** `classify_request` (LLM structured JSON intake) $\rightarrow$ `fetch_order` (SQLite order + line-item lookup in `data/meridian.db`).
  - **Parallelisation:** `parallel_checks` executes Policy RAG (`ask_with_rag`) and Fraud/duplicate-refund checks concurrently via `ThreadPoolExecutor`.
  - **Routing:** `compute_and_route` deterministically routes `<= ₹5,000` to `AUTO_APPROVE`, `> ₹5,000` to `HUMAN_APPROVAL`, and invalid/fraud claims to `REJECT`.
  - **Interrupt & Resume + Edit-the-Amount:** Pauses at `PAUSED_APPROVAL`, exits cleanly without holding terminal/RAM open, and resumes via `desk workflow approve <run_id> [--amount <edited_inr>]` or `reject`.
  - **Idempotent Side Effects:** `execute_refund` and `draft_and_notify` check `idempotency_ledger` before executing, guaranteeing zero duplicate payouts or emails on crash/replay.
  - **Evaluator-Optimiser Loop:** `draft_and_notify` runs a **Drafter LLM $\rightarrow$ Critic LLM** review loop (up to 2 revision rounds) before writing the customer email to `outbox/`.
  - **Checkpoint Replay (`replay_workflow_from_step`):** Replays an existing run from any checkpoint step with an updated prompt.
- `desk/workflow/server.py` & `desk/cli.py`:
  - Added `desk workflow start | status | approve | reject | timeline | escalate | replay | serve` plus a lightweight HTTP approval endpoint (`GET /workflows/<id>`, `POST /workflows/<id>/decision`).

### Key Benchmark & Verification Results
- **Durable Pause, Restart & Edit-the-Amount (`wf_20261202_103037_a30ff8`):**
  - Started ₹7,500 goodwill refund on `MS-10388`; paused at `PAUSED_APPROVAL` and exited cleanly.
  - Resumed in a new process as Ops Manager Priya with edited amount **`--amount 6000`**, executed `TXN-A30FF8-MS-10388`, passed Evaluator-Optimiser on Round 1 (`score: 9/10`), and wrote `outbox/20261202T103725Z_wf_20261202_103037_a30ff8_ms-10388_refund.md`.
- **Exactly-Once Idempotency:** Re-running `_step_execute_refund` and `_step_draft_and_notify` on `wf_20261202_103037_a30ff8` logged `IDEMPOTENCY_HIT` (`replay: True`) and reused `TXN-A30FF8-MS-10388` with zero duplicate side effects.
- **10-Run Determinism:** Running the same refund request 10 times produced **1 unique step path (`10/10` identical order)** vs. non-deterministic LLM routing in Challenge 10.
- **Checkpoint Replay:** Replaying `wf_20261202_120543_69548e` from `classify_request` with a stricter 5-word prompt updated the extracted reason cleanly.

### Break It Takeaways (Motivating Next Challenge)
1. **Single-Context Bottleneck on 500-Order Quarterly Audit:** Simulating a single sequential context window auditing 500 orders forced repeated rolling compactions (~15 minutes at ~1.8s/LLM turn) and evicted early and mid-run anomalies (`Order #3` and `Order #300` were both lost from active context while only tail `Order #498` remained intact).
2. **Need for Map-Reduce / Multi-Agent Fan-Out:** Batch audits across hundreds of records require fan-out/fan-in worker isolation (each worker auditing one order or shard in a fresh context and emitting structured findings to an aggregator) rather than cramming 500 records into one linear conversation.
