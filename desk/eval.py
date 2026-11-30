import json
from pathlib import Path


def _norm_str(val: str | None) -> str:
    return (val or "").strip().lower()


def _items_match(pred_items: list[dict], gold_items: list[dict]) -> bool:
    if len(pred_items) != len(gold_items):
        return False
    for p, g in zip(pred_items, gold_items):
        if _norm_str(p.get("sku")) != _norm_str(g.get("sku")):
            return False
        if float(p.get("quantity", -1)) != float(g.get("quantity", -2)):
            return False
        if _norm_str(p.get("unit")) != _norm_str(g.get("unit")):
            return False
    return True


def evaluate_results(results_path: Path, truth_path: Path) -> None:
    preds = {
        row["email_id"]: row
        for row in (
            json.loads(line)
            for line in results_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        )
    }
    truths = [
        json.loads(line)
        for line in truth_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    fields = [
        "customer",
        "primary_intent",
        "all_intents_set",
        "line_items",
        "requested_date",
        "urgency",
    ]
    correct = {f: 0 for f in fields}
    mismatches = []

    for gold in truths:
        eid = gold["email_id"]
        pred = preds.get(eid)
        if not pred:
            mismatches.append((eid, "MISSING", "Not found in results.jsonl"))
            continue

        # 1. customer (match if email address is contained in customer string)
        if _norm_str(gold["customer"]) in _norm_str(pred.get("customer")):
            correct["customer"] += 1
        else:
            mismatches.append((eid, "customer", f"pred={pred.get('customer')!r} vs gold={gold['customer']!r}"))

        # 2. primary_intent
        if pred.get("primary_intent") == gold["primary_intent"]:
            correct["primary_intent"] += 1
        else:
            mismatches.append((eid, "primary_intent", f"pred={pred.get('primary_intent')!r} vs gold={gold['primary_intent']!r}"))

        # 3. all_intents_set (primary + secondary combined as a set)
        pred_set = {pred.get("primary_intent")} | set(pred.get("secondary_intents", []))
        gold_set = {gold["primary_intent"]} | set(gold.get("secondary_intents", []))
        if pred_set == gold_set:
            correct["all_intents_set"] += 1
        else:
            mismatches.append((eid, "all_intents_set", f"pred={sorted(pred_set)} vs gold={sorted(gold_set)}"))

        # 4. line_items (count, sku, quantity, unit)
        if _items_match(pred.get("line_items", []), gold.get("line_items", [])):
            correct["line_items"] += 1
        else:
            mismatches.append((eid, "line_items", f"pred={pred.get('line_items')} vs gold={gold.get('line_items')}"))

        # 5. requested_date
        if _norm_str(pred.get("requested_date")) == _norm_str(gold.get("requested_date")):
            correct["requested_date"] += 1
        else:
            mismatches.append((eid, "requested_date", f"pred={pred.get('requested_date')!r} vs gold={gold.get('requested_date')!r}"))

        # 6. urgency
        if pred.get("urgency") == gold["urgency"]:
            correct["urgency"] += 1
        else:
            mismatches.append((eid, "urgency", f"pred={pred.get('urgency')!r} vs gold={gold.get('urgency')!r}"))

    total = len(truths)
    print(f"Field-Level Accuracy Report ({total} labeled emails):\n")
    print(f"{'Field':<20} {'Correct':<10} {'Accuracy':<10}")
    print("-" * 40)
    for f in fields:
        acc = (correct[f] / total) * 100 if total else 0.0
        print(f"{f:<20} {correct[f]}/{total:<8} {acc:>6.1f}%")

    overall = sum(correct.values()) / (total * len(fields)) * 100 if total else 0.0
    print("-" * 40)
    print(f"{'OVERALL':<20} {sum(correct.values())}/{total * len(fields):<8} {overall:>6.1f}%")

    if mismatches:
        print("\nMismatches:")
        for eid, field, detail in mismatches:
            print(f"  - {eid} [{field}]: {detail}")