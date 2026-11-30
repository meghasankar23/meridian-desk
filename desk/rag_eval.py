import json
from pathlib import Path
from typing import Any
from desk.client import _get_client_and_model
from desk.rag import ask_with_rag, retrieve_chunks

GOLDEN_PATH = Path("data/golden_rag.jsonl")

FAITHFULNESS_JUDGE_PROMPT = [
    {
        "text": (
            "You are a strict RAG faithfulness auditor. Given RETRIEVED CHUNKS and a GENERATED ANSWER, "
            "determine whether every factual claim in the GENERATED ANSWER is directly supported by the "
            "RETRIEVED CHUNKS.\n"
            "Reply with ONLY a JSON object in this exact format:\n"
            '{"faithful": true, "reason": "one short sentence"}'
        )
    }
]


def _chunk_matches_target(chunk: dict[str, Any], item: dict[str, str]) -> bool:
    source_ok = chunk.get("metadata", {}).get("source") == item["expected_source"]
    if not source_ok:
        return False
    # Match either section metadata or heading/key phrase inside chunk text
    meta_section = chunk.get("metadata", {}).get("section", "")
    if meta_section and item["expected_section"].lower() in meta_section.lower():
        return True
    text_lower = chunk.get("text", "").lower()
    sec_title = item["expected_section"].split(".", 1)[-1].strip().lower()
    return sec_title in text_lower


def _judge_faithfulness(question: str, chunks: list[dict[str, Any]], answer: str) -> tuple[float, str]:
    client, model_id = _get_client_and_model()
    ctx = "\n\n---\n\n".join(f"[{c['id']}]\n{c['text']}" for c in chunks)
    user_msg = f"RETRIEVED CHUNKS:\n{ctx}\n\nQUESTION: {question}\n\nGENERATED ANSWER:\n{answer}"
    resp = client.converse(
        modelId=model_id,
        system=FAITHFULNESS_JUDGE_PROMPT,
        messages=[{"role": "user", "content": [{"text": user_msg}]}],
        inferenceConfig={"maxTokens": 150, },
    )
    raw = "".join(b.get("text", "") for b in resp["output"]["message"]["content"]).strip()
    try:
        start = raw.find("{")
        end = raw.rfind("}")
        parsed = json.loads(raw[start : end + 1])
        return (1.0 if parsed.get("faithful") else 0.0), parsed.get("reason", "")
    except Exception:
        return (1.0 if "true" in raw.lower() else 0.0), raw[:80]


def evaluate_rag_pipeline(
    label: str,
    retrieve_fn=retrieve_chunks,
    ask_fn=ask_with_rag,
    golden_path: Path = GOLDEN_PATH,
    judge_sample_indices: tuple[int, ...] = (0, 5, 12, 18, 22, 23, 24, 28, 30, 38),
) -> dict[str, Any]:
    items = [
        json.loads(line)
        for line in golden_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    hits_at_5 = 0
    rr_sum = 0.0
    missed_ids: list[str] = []

    for i, item in enumerate(items, 1):
        print(f"Evaluating [{i}/{len(items)}] {item['id']}...", flush=True)
        results = retrieve_fn(item["question"], top_k=5)
        rank_found = 0
        for rank, chunk in enumerate(results, start=1):
            if _chunk_matches_target(chunk, item):
                rank_found = rank
                break
        if rank_found > 0:
            hits_at_5 += 1
            rr_sum += 1.0 / rank_found
        else:
            missed_ids.append(item["id"])

    recall_at_5 = hits_at_5 / len(items)
    mrr = rr_sum / len(items)

    # Faithfulness audit on 10 stratified questions
    faithful_scores: list[float] = []
    spot_checks: list[dict[str, str]] = []
    for idx in judge_sample_indices:
        if idx >= len(items):
            continue
        item = items[idx]
        rag_out = ask_fn(item["question"], top_k=5)
        score, reason = _judge_faithfulness(item["question"], rag_out["chunks"], rag_out["answer"])
        faithful_scores.append(score)
        if idx in (18, 23):  # Q19 (conflict) and Q24 (MS-VLV-0200) for manual spot-check
            spot_checks.append(
                {
                    "id": item["id"],
                    "question": item["question"],
                    "answer": rag_out["answer"],
                    "judge_score": str(score),
                    "judge_reason": reason,
                }
            )

    faithfulness = sum(faithful_scores) / len(faithful_scores) if faithful_scores else 0.0

    print(f"\n=== RAG Evaluation: {label} ===")
    print(f"Recall@5:     {recall_at_5:.3f} ({hits_at_5}/{len(items)})")
    print(f"MRR:          {mrr:.3f}")
    print(f"Faithfulness: {faithfulness:.3f} ({int(sum(faithful_scores))}/{len(faithful_scores)} LLM-judged)")
    if missed_ids:
        print(f"Missed Qs:    {', '.join(missed_ids)}")
    print("\n--- Manual Spot-Check Samples ---")
    for sc in spot_checks:
        print(f"[{sc['id']}] Q: {sc['question']}")
        print(f"Answer: {sc['answer'].strip()}")
        print(f"Judge:  {sc['judge_score']} ({sc['judge_reason']})\n")

    return {
        "label": label,
        "recall_at_5": recall_at_5,
        "mrr": mrr,
        "faithfulness": faithfulness,
        "missed": missed_ids,
    }


if __name__ == "__main__":
    evaluate_rag_pipeline(label="0. Naive RAG Baseline (Ch 04)")
