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