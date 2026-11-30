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