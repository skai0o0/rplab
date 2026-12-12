"""Aggregate anonymous score sheets exported by /quality, without exporting chat text."""
import argparse
from collections import Counter
import json
import math
from pathlib import Path
from statistics import mean


CATALOG = json.loads(Path(__file__).with_name("quality_scenes.json").read_text(encoding="utf-8"))
SCENES = [scene["id"] for scene in CATALOG["scenes"]]
CRITERIA = [item["id"] for item in CATALOG["criteria"]]
MODES = ("v2", "simulation")


def validate(row):
    if row["scene_id"] not in [*SCENES, "custom"]:
        raise ValueError("Unknown scene")
    for mode in MODES:
        scores, issues, metrics = (row[k][mode] for k in ("ratings", "issues", "metrics"))
        if set(scores) != set(CRITERIA) or not all(type(x) is int and 1 <= x <= 5 for x in scores.values()):
            raise ValueError("Incomplete ratings or score outside 1–5")
        if not all(type(value) is bool for value in (issues["knowledge"], issues["false_refusal"], metrics["repeated_silence"])):
            raise ValueError("Invalid issue flag")
        if type(metrics["silences"]) is not int or metrics["silences"] < 0:
            raise ValueError("Invalid silence count")
        for key in ("first_token_ms", "elapsed_ms", "cost"):
            value = metrics[key]
            if value is not None and (type(value) not in (int, float) or not math.isfinite(value) or value < 0):
                raise ValueError("Invalid usage metric")


def timings(values):
    known = sorted(x for x in values if x is not None)
    result = {"measured": len(known)}
    for p in (50, 95):
        result[f"p{p}"] = known[math.ceil(p * len(known) / 100) - 1] if known else None
    return result


def summarize(sheets):
    rows = []
    for sheet in sheets:
        if sheet.get("version") != 1 or not isinstance(sheet.get("scores"), list) or not sheet["scores"]:
            raise ValueError("Expected a version 1 score sheet")
        for row in sheet["scores"]:
            validate(row)
            rows.append(row)
    if not rows:
        raise ValueError("No comparisons")
    counts = Counter(r["scene_id"] for r in rows)
    report = {"pairs": len(rows), "catalog_scenes": sum(item in counts for item in SCENES),
              "pairs_per_scene": dict(counts), "missing_scenes": [item for item in SCENES if item not in counts]}
    for mode in MODES:
        metrics = [r["metrics"][mode] for r in rows]
        costs = [m["cost"] for m in metrics if m["cost"] is not None]
        report[mode] = {
            "mean_scores": {c: round(mean(r["ratings"][mode][c] for r in rows), 2) for c in CRITERIA},
            "knowledge_flags": sum(r["issues"][mode]["knowledge"] for r in rows),
            "false_refusal_flags": sum(r["issues"][mode]["false_refusal"] for r in rows),
            "silent_turns": sum(m["silences"] for m in metrics),
            "pairs_with_repeated_silence": sum(m["repeated_silence"] for m in metrics),
            "cost_measured": len(costs), "known_cost": round(sum(costs), 8) if costs else None,
            **{key: timings(m[key] for m in metrics) for key in ("first_token_ms", "elapsed_ms")},
        }
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="+", type=Path)
    args = parser.parse_args()
    try:
        if len({p.resolve() for p in args.files}) != len(args.files):
            raise ValueError("Duplicate score file")
        result = summarize(json.loads(p.read_text(encoding="utf-8-sig")) for p in args.files)
    except (OSError, ValueError, TypeError, AttributeError, KeyError, OverflowError):
        parser.error("Use distinct, complete score sheets exported by /quality.")
    print(json.dumps(result, indent=2))
