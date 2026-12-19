"""Tests for ring detection and its evaluation (issue #24), on tiny hand-made graphs."""

import random
from datetime import UTC, datetime, timedelta

import pytest

from data.graph.detect_rings import Edge, detect, find_hubs, load_config, parse_time
from data.graph.evaluate_rings import evaluate, jaccard

CFG = load_config("data/graph/config/detect_v1.yaml")
T0 = datetime(2025, 1, 1, 9, 0, tzinfo=UTC)


def claim(cid: str, claimant: str, day: float, **links: str) -> list[Edge]:
    """Edges for one claim: claim('C1', 'P1', 0, tow='T1', repair_shop='S1')."""
    return [Edge(cid, lt, ent, claimant, T0 + timedelta(days=day)) for lt, ent in links.items()]


def background(n: int = 40) -> list[Edge]:
    """Honest claims, each with its own vendors, so every vendor has a normal load."""
    edges = []
    for i in range(n):
        edges += claim(f"B{i:03d}", f"BP{i}", i * 3, tow=f"T{i % 20}", repair_shop=f"S{i}")
    return edges


def ring_ids(result: dict) -> list[str]:
    return [r["ring_id"] for r in result["rings"] if not r["oversized"]]


def test_staged_ring_sharing_two_vendors_is_found_with_evidence():
    edges = background()
    for i in range(3):
        edges += claim(f"R{i}", f"RP{i}", i * 10, tow="T_RING", repair_shop="S_RING")
    result = detect(edges, CFG)
    assert ring_ids(result) == ["RING-R0"]
    ev = [e for e in result["evidence"] if e["ring_id"] == "RING-R0"]
    assert {(e["link_type"], e["entity_id"]) for e in ev} == {
        ("tow", "T_RING"), ("repair_shop", "S_RING")}  # AT-S2-2: entity and type named


def test_one_shared_vendor_is_not_evidence():
    edges = background()
    for i in range(3):
        edges += claim(f"R{i}", f"RP{i}", i * 10, tow="T_RING", repair_shop=f"S_OWN{i}")
    assert ring_ids(detect(edges, CFG)) == []


def test_shared_vendors_far_apart_in_time_are_not_evidence():
    edges = background()
    for i in range(3):
        edges += claim(f"R{i}", f"RP{i}", i * 200, tow="T_RING", repair_shop="S_RING")
    assert ring_ids(detect(edges, CFG)) == []


def test_shared_phone_between_different_claimants_is_evidence():
    edges = background()
    for i in range(3):
        edges += claim(f"R{i}", f"RP{i}", i * 5, phone="PHONE_X", address=f"A{i}")
    assert ring_ids(detect(edges, CFG)) == ["RING-R0"]


def test_one_claimant_filing_often_is_not_a_ring():
    edges = background()
    for i in range(4):
        edges += claim(f"R{i}", "SAME_PERSON", i * 5, phone="PHONE_X", tow="T_RING",
                       repair_shop="S_RING")
    assert ring_ids(detect(edges, CFG)) == []


def test_hub_vendor_is_ignored_and_creates_no_ring():
    edges = background()
    for i in range(30):  # one tow company used by far more claimants than any other
        edges += claim(f"H{i:03d}", f"HP{i}", i, tow="T_HUB", repair_shop="S_BUSY")
    result = detect(edges, CFG)
    assert {"link_type": "tow", "entity_id": "T_HUB"} in result["hubs"]
    assert result["rings"] == []  # AT-S2-5: no ring, not even an oversized one


def test_oversized_component_is_flagged_not_scored():
    cfg = {**CFG, "size_cap": 4}
    edges = background()
    for i in range(6):
        edges += claim(f"R{i}", f"RP{i}", i, phone="PHONE_X")
    result = detect(edges, cfg)
    (ring,) = result["rings"]
    assert ring["oversized"] and ring["ring_score"] == 0.0  # AT-S2-4
    assert ring_ids(result) == []


def test_pairs_are_below_the_minimum_ring_size():
    edges = background()
    edges += claim("R0", "RP0", 0, phone="PHONE_X") + claim("R1", "RP1", 1, phone="PHONE_X")
    assert detect(edges, CFG)["rings"] == []


def test_same_edges_in_any_order_give_the_same_result():
    edges = background()
    for i in range(5):
        edges += claim(f"R{i}", f"RP{i}", i, tow="T_RING", repair_shop="S_RING", phone="PX")
    shuffled = edges[:]
    random.Random(7).shuffle(shuffled)
    assert detect(edges, CFG) == detect(shuffled, CFG)  # AT-S2-6


def test_find_hubs_uses_distinct_claimants_not_claims():
    edges = background()
    for i in range(60):  # one person, many claims, same tow company: not a hub
        edges += claim(f"X{i}", "SAME_PERSON", i, tow="T_LOYAL")
    assert ("tow", "T_LOYAL") not in find_hubs(edges, CFG)


@pytest.mark.parametrize("text", ["2025-03-01 10:00:00", "2025-03-01 10:00:00 UTC",
                                  "2025-03-01T10:00:00Z"])
def test_parse_time_accepts_bigquery_and_iso_formats(text):
    assert parse_time(text) == datetime(2025, 3, 1, 10, 0, tzinfo=UTC)


# --- evaluation ----------------------------------------------------------------------

def test_jaccard():
    assert jaccard({"A", "B", "C", "D", "E"}, {"A", "B", "C", "D", "X"}) == pytest.approx(4 / 6)
    assert jaccard(set(), set()) == 0.0


def _planted(ring_id: str, size: str, claims: str, ring_type: str = "staged_collision"):
    return [{"ring_id": ring_id, "ring_size": size, "ring_type": ring_type, "claim_id": c,
             "claimant_id": f"p{c}"} for c in claims]


def test_evaluate_counts_precision_recall_by_size_type_and_decoys():
    planted = _planted("P1", "3", "ABC") + _planted("P2", "5", "DEFGH", "shared_identity")
    rings = [{"ring_id": r, "oversized": "False"} for r in ("D1", "D2", "D3")]
    members = ([{"ring_id": "D1", "claim_id": c, "claimant_id": f"p{c}"} for c in "ABCZ"]
               + [{"ring_id": "D2", "claim_id": c, "claimant_id": f"p{c}"} for c in "DE"]
               + [{"ring_id": "D3", "claim_id": c, "claimant_id": "home"} for c in "XY"])
    decoys = [{"decoy_type": "hub_vendor", "link_type": "tow_vendor", "link_id": "T9",
               "claimant_id": "", "claim_id": ""},
              {"decoy_type": "shared_household", "link_type": "address", "link_id": "h",
               "claimant_id": "home", "claim_id": ""}]
    report = evaluate(rings, members, [("tow", "T9")], planted, decoys)
    assert report["graded_by"] == "people"
    assert report["rings_matched"] == 1  # D1 matches P1 (3 of 4); D2 too small for P2
    assert report["precision"] == pytest.approx(1 / 3, abs=0.001)
    assert report["recall_by_size"]["3"]["recall"] == 1.0
    assert report["recall_by_size"]["5"]["recall"] == 0.0
    assert report["recall_by_type"]["staged_collision"]["recall"] == 1.0
    assert report["hub_vendors_ignored"] == 1
    assert report["false_rings_touching_households"] == 1


def test_right_people_with_their_other_claims_count_as_found():
    planted = _planted("P1", "3", "ABC", "shared_identity")
    # The detected ring holds the same three people, plus four more claims of theirs.
    members = [{"ring_id": "D1", "claim_id": c, "claimant_id": f"p{c}"} for c in "ABC"]
    members += [{"ring_id": "D1", "claim_id": "A2", "claimant_id": "pA"},
                {"ring_id": "D1", "claim_id": "B2", "claimant_id": "pB"},
                {"ring_id": "D1", "claim_id": "C2", "claimant_id": "pC"},
                {"ring_id": "D1", "claim_id": "C3", "claimant_id": "pC"}]
    report = evaluate([{"ring_id": "D1", "oversized": "False"}], members, [], planted, [])
    assert report["recall"] == 1.0 and report["precision"] == 1.0  # same people
    assert report["by_claims"]["recall"] == 0.0  # by claims: 3 of 7, below 0.5


def test_strong_evidence_outranks_weak_evidence():
    edges = background()
    for i in range(3):  # three strangers sharing a phone
        edges += claim(f"P{i}", f"PP{i}", i, phone="PHONE_X")
    for i in range(3):  # a family of three sharing an address
        edges += claim(f"F{i}", f"FP{i}", 100 + i, address="HOME_Y")
    result = detect(edges, CFG)
    scores = {r["ring_id"]: r["ring_score"] for r in result["rings"]}
    assert scores["RING-P0"] > scores["RING-F0"] > 0


def test_precision_at_top_n_counts_only_the_highest_scores():
    planted = _planted("P1", "3", "ABC")
    rings = [{"ring_id": f"D{i:03d}", "oversized": "False", "ring_score": "0.1"}
             for i in range(30)]
    rings[0]["ring_score"] = "0.9"  # the real ring is ranked first
    members = [{"ring_id": "D000", "claim_id": c, "claimant_id": f"p{c}"} for c in "ABC"]
    members += [{"ring_id": f"D{i:03d}", "claim_id": f"X{i}", "claimant_id": f"x{i}"}
                for i in range(1, 30)]
    report = evaluate(rings, members, [], planted, [])
    assert report["precision_at"] == {"25": 0.04}  # 1 of the top 25; fewer than 50 rings
