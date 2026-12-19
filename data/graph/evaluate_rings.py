"""Grade detected rings against the planted truth (issue #24, AT-S2-1 and AT-S2-5).

A detected ring matches a planted ring when their sets of people (claimants) have Jaccard
similarity of at least `match_threshold` (shared / all in either). Reports precision over
scored rings, precision in the top 25, 50 and 100 by ring_score (how far an investigator
works down the list), recall by planted ring size and type, the same grades by claims for
comparison, whether the planted hub vendor was treated as a hub, and how many unmatched
rings touch the honest household decoys.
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
TOP_N = (25, 50, 100)  # how far down the list an investigator might work


def _read(path: Path) -> list[dict]:
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def jaccard(a: set[str], b: set[str]) -> float:
    return len(a & b) / len(a | b) if a | b else 0.0


def _match(detected: dict[str, set[str]], truth: dict[str, set[str]],
           threshold: float) -> tuple[set[str], set[str]]:
    """Detected rings that match a planted ring, and planted rings that were found."""
    ring_of: dict[str, set[str]] = defaultdict(set)
    for rid, items in truth.items():
        for item in items:
            ring_of[item].add(rid)
    matched, found = set(), set()
    for rid, items in sorted(detected.items()):
        for truth_id in sorted(set().union(*(ring_of[i] for i in items if i in ring_of))):
            if jaccard(items, truth[truth_id]) >= threshold:
                matched.add(rid)
                found.add(truth_id)
    return matched, found


def _summary(detected: dict, truth: dict, matched: set[str], found: set[str]) -> dict:
    return {
        "rings_matched": len(matched),
        "precision": round(len(matched) / len(detected), 3) if detected else 0.0,
        "planted_found": len(found),
        "recall": round(len(found) / len(truth), 3) if truth else 0.0,
    }


def _recall_by(group: dict[str, str], found: set[str]) -> dict:
    out = {}
    for key in sorted(set(group.values()), key=lambda k: (len(k), k)):  # 3, 5, 10
        ids = [rid for rid, g in group.items() if g == key]
        hit = sum(1 for rid in ids if rid in found)
        out[key] = {"planted": len(ids), "found": hit, "recall": round(hit / len(ids), 3)}
    return out


def evaluate(rings: list[dict], members: list[dict], hubs: list[tuple[str, str]],
             planted: list[dict], decoys: list[dict],
             threshold: float = MATCH_THRESHOLD) -> dict:
    """Grade by people (claimants) first; claim-level grades are kept for transparency.

    A ring is a group of people acting together. Shared-identity evidence cannot tell a
    member's ring claim from their other claims (both carry the same phone or address),
    so a detected ring holding the right people plus their other claims counts as found.
    """
    scored = {r["ring_id"] for r in rings if str(r["oversized"]) not in ("True", "true")}
    det_claims: dict[str, set[str]] = defaultdict(set)
    det_people: dict[str, set[str]] = defaultdict(set)
    for m in members:
        if m["ring_id"] in scored:
            det_claims[m["ring_id"]].add(m["claim_id"])
            det_people[m["ring_id"]].add(m["claimant_id"])

    true_claims: dict[str, set[str]] = defaultdict(set)
    true_people: dict[str, set[str]] = defaultdict(set)
    size: dict[str, str] = {}
    ring_type: dict[str, str] = {}
    for row in planted:
        true_claims[row["ring_id"]].add(row["claim_id"])
        true_people[row["ring_id"]].add(row["claimant_id"])
        size[row["ring_id"]] = str(row["ring_size"])
        ring_type[row["ring_id"]] = row.get("ring_type", "unknown")

    matched, found = _match(det_people, true_people, threshold)
    c_matched, c_found = _match(det_claims, true_claims, threshold)

    hub_vendors = {(d["link_type"].removesuffix("_vendor"), d["link_id"])
                   for d in decoys if d["decoy_type"] == "hub_vendor"}
    household = {d["claimant_id"] for d in decoys if d["decoy_type"] == "shared_household"}
    unmatched = [rid for rid in det_people if rid not in matched]
    ranked = [r["ring_id"] for r in sorted(
        (r for r in rings if r["ring_id"] in det_people),
        key=lambda r: (-float(r.get("ring_score") or 0), r["ring_id"]))]
    precision_at = {str(n): round(sum(1 for rid in ranked[:n] if rid in matched) / n, 3)
                    for n in TOP_N if len(ranked) >= n}
    return {
        "match_threshold": threshold,
        "graded_by": "people",
        "rings_scored": len(det_people),
        **_summary(det_people, true_people, matched, found),
        "planted_rings": len(true_people),
        "recall_by_size": _recall_by(size, found),
        "recall_by_type": _recall_by(ring_type, found),
        "precision_at": precision_at,
        "by_claims": _summary(det_claims, true_claims, c_matched, c_found),
        "hub_vendors_planted": len(hub_vendors),
        "hub_vendors_ignored": len(hub_vendors & set(hubs)),
        "false_rings_touching_households": sum(
            1 for rid in unmatched if det_people[rid] & household),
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
    print(f"graded by people (claimants), match = Jaccard >= {report['match_threshold']}")
    print(f"precision {report['precision']} ({report['rings_matched']} of "
          f"{report['rings_scored']} scored rings match a planted ring)")
    print(f"recall    {report['recall']} ({report['planted_found']} of "
          f"{report['planted_rings']} planted rings found)")
    for group in ("recall_by_size", "recall_by_type"):
        for key, r in report[group].items():
            print(f"  {key:>16}: {r['found']:>3} of {r['planted']:>3}  recall {r['recall']}")
    for n, value in report["precision_at"].items():
        print(f"  precision in the top {n:>3} by ring_score: {value}")
    c = report["by_claims"]
    print(f"graded by claims (for comparison): precision {c['precision']} recall {c['recall']}")
    print(f"planted hub vendors ignored: {report['hub_vendors_ignored']} of "
          f"{report['hub_vendors_planted']}")
    print(f"false rings touching household decoys: "
          f"{report['false_rings_touching_households']}")


if __name__ == "__main__":
    main()
