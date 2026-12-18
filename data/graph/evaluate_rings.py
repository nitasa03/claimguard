"""Grade detected rings against the planted truth (issue #24, AT-S2-1 and AT-S2-5).

A detected ring matches a planted ring when their claim sets have Jaccard similarity of
at least `match_threshold` (shared claims / all claims in either). Reports precision over
scored rings, recall by planted ring size, whether the planted hub vendor was treated as a
hub, and how many unmatched rings touch the honest household decoys.
The planted truth is read from local files only; it is never loaded into the warehouse.

Usage:
    python -m data.graph.evaluate_rings --detected .local/graph/detected \
        --truth .local/claims_world_truth
"""

from __future__ import annotations

import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path

MATCH_THRESHOLD = 0.5


def _read(path: Path) -> list[dict]:
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def jaccard(a: set[str], b: set[str]) -> float:
    return len(a & b) / len(a | b) if a | b else 0.0


def evaluate(rings: list[dict], members: list[dict], hubs: list[tuple[str, str]],
             planted: list[dict], decoys: list[dict],
             threshold: float = MATCH_THRESHOLD) -> dict:
    scored = {r["ring_id"] for r in rings if str(r["oversized"]) not in ("True", "true")}
    detected: dict[str, set[str]] = defaultdict(set)
    claimants_of: dict[str, set[str]] = defaultdict(set)
    for m in members:
        if m["ring_id"] in scored:
            detected[m["ring_id"]].add(m["claim_id"])
            claimants_of[m["ring_id"]].add(m["claimant_id"])

    truth: dict[str, set[str]] = defaultdict(set)
    size: dict[str, int] = {}
    for row in planted:
        truth[row["ring_id"]].add(row["claim_id"])
        size[row["ring_id"]] = int(row["ring_size"])
    ring_of = {c: rid for rid, claims in truth.items() for c in claims}

    matched_detected, found = set(), set()
    for rid, claims in sorted(detected.items()):
        for truth_id in sorted({ring_of[c] for c in claims if c in ring_of}):
            if jaccard(claims, truth[truth_id]) >= threshold:
                matched_detected.add(rid)
                found.add(truth_id)

    recall_by_size = {}
    for s in sorted(set(size.values())):
        ids = [rid for rid, n in size.items() if n == s]
        hit = sum(1 for rid in ids if rid in found)
        recall_by_size[str(s)] = {"planted": len(ids), "found": hit,
                                  "recall": round(hit / len(ids), 3)}

    hub_vendors = {(d["link_type"].removesuffix("_vendor"), d["link_id"])
                   for d in decoys if d["decoy_type"] == "hub_vendor"}
    household = {d["claimant_id"] for d in decoys if d["decoy_type"] == "shared_household"}
    unmatched = [rid for rid in detected if rid not in matched_detected]
    return {
        "match_threshold": threshold,
        "rings_scored": len(detected),
        "rings_matched": len(matched_detected),
        "precision": round(len(matched_detected) / len(detected), 3) if detected else 0.0,
        "planted_rings": len(truth),
        "planted_found": len(found),
        "recall": round(len(found) / len(truth), 3) if truth else 0.0,
        "recall_by_size": recall_by_size,
        "hub_vendors_planted": len(hub_vendors),
        "hub_vendors_ignored": len(hub_vendors & set(hubs)),
        "false_rings_touching_households": sum(
            1 for rid in unmatched if claimants_of[rid] & household),
    }


def main() -> None:
    p = argparse.ArgumentParser(description="Grade detected rings against planted truth.")
    p.add_argument("--detected", type=Path, default=Path(".local/graph/detected"))
    p.add_argument("--truth", type=Path, default=Path(".local/claims_world_truth"))
    a = p.parse_args()
    hubs = [tuple(r.values()) for r in _read(a.detected / "hubs.csv")]
    report = evaluate(_read(a.detected / "rings.csv"), _read(a.detected / "members.csv"),
                      hubs, _read(a.truth / "planted_rings.csv"),
                      _read(a.truth / "planted_decoys.csv"))
    (a.detected / "evaluation.json").write_text(json.dumps(report, indent=2) + "\n")
    print(f"precision {report['precision']} ({report['rings_matched']} of "
          f"{report['rings_scored']} scored rings match a planted ring)")
    print(f"recall    {report['recall']} ({report['planted_found']} of "
          f"{report['planted_rings']} planted rings found)")
    for s, r in report["recall_by_size"].items():
        print(f"  size {s:>2}: {r['found']:>3} of {r['planted']:>3}  recall {r['recall']}")
    print(f"planted hub vendors ignored: {report['hub_vendors_ignored']} of "
          f"{report['hub_vendors_planted']}")
    print(f"false rings touching household decoys: "
          f"{report['false_rings_touching_households']}")


if __name__ == "__main__":
    main()
