"""Detect suspected fraud rings from the claim-entity edge table (issue #24, scenario S2).

Input: the gold edge table from #23, exported to CSV (claim_id, link_type, entity_id,
claimant_id, report_datetime). Steps:
  1. Hubs: vendors far above their type's median distinct claimants, and phones or
     addresses shared by very many claimants, get weight 0 (AT-S2-5).
  2. Claim-claim links, only on strong evidence between different claimants:
     a shared phone or address, or at least `min_shared_vendors` shared non-hub vendors,
     within a time window. Every link keeps its evidence: entity and type (AT-S2-2).
  3. Connected components (networkx). Groups below `min_ring_size` are dropped; groups
     above `size_cap` are flagged as oversized and not scored as one ring (AT-S2-4).
  4. An explainable score per ring: evidence strength (sum of the configured weights of
     its link types, capped at 1) x density x a size factor that grows with claimants.
     Weak groups (address only: often families; tow + repair only: sometimes chance)
     sink below strong ones (a shared phone; three shared businesses).
No randomness: the same edges and config give the same output (AT-S2-6).

Usage:
    python -m data.graph.detect_rings --edges .local/graph/edges.csv \
        --config data/graph/config/detect_v1.yaml --out .local/graph/detected
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import statistics
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import combinations
from pathlib import Path

import networkx as nx
import yaml

RING_COLUMNS = ["ring_id", "claims", "claimants", "entities", "link_types", "span_days",
                "density", "ring_score", "oversized"]
MEMBER_COLUMNS = ["ring_id", "claim_id", "claimant_id", "report_datetime"]
EVIDENCE_COLUMNS = ["ring_id", "claim_a", "claim_b", "link_type", "entity_id"]
HUB_COLUMNS = ["link_type", "entity_id"]


@dataclass(frozen=True)
class Edge:
    claim_id: str
    link_type: str
    entity_id: str
    claimant_id: str
    reported: datetime


def load_config(path: str | Path) -> dict:
    return yaml.safe_load(Path(path).read_text())


def parse_time(text: str) -> datetime:
    """Read '2025-03-01 10:00:00', '2025-03-01 10:00:00 UTC' or '2025-03-01T10:00:00Z' as UTC."""
    clean = text.replace(" UTC", "").replace("Z", "").replace("T", " ")
    return datetime.fromisoformat(clean).replace(tzinfo=UTC)


def read_edges(path: str | Path) -> list[Edge]:
    with open(path, encoding="utf-8", newline="") as f:
        return [Edge(r["claim_id"], r["link_type"], r["entity_id"], r["claimant_id"],
                     parse_time(r["report_datetime"]))
                for r in csv.DictReader(f)]


# --- 1. hubs ------------------------------------------------------------------------

def find_hubs(edges: list[Edge], cfg: dict) -> set[tuple[str, str]]:
    """(link_type, entity_id) pairs that must not create links."""
    claimants: dict[tuple[str, str], set[str]] = defaultdict(set)
    for e in edges:
        claimants[(e.link_type, e.entity_id)].add(e.claimant_id)
    hubs = set()
    for link_type in cfg["vendor_link_types"]:
        counts = {k: len(v) for k, v in claimants.items() if k[0] == link_type}
        if not counts:
            continue
        limit = cfg["hub_factor"] * statistics.median(counts.values())
        hubs.update(k for k, n in counts.items() if n > limit)
    for link_type in cfg["identity_link_types"]:
        hubs.update(k for k, v in claimants.items()
                    if k[0] == link_type and len(v) > cfg["identity_max_claimants"])
    return hubs


# --- 2. claim-claim links with evidence ----------------------------------------------

def _days_apart(a: Edge, b: Edge) -> float:
    return abs((a.reported - b.reported).total_seconds()) / 86400


def _link_group(graph: nx.Graph, group: list[Edge], window: float,
                evidence: list[tuple[str, str]]) -> None:
    """Link every pair in the group from different claimants within the window."""
    group = sorted(group, key=lambda e: (e.reported, e.claim_id))
    for i, a in enumerate(group):
        for b in group[i + 1:]:
            if _days_apart(a, b) > window:
                break  # sorted by time: later claims are even further apart
            if a.claimant_id == b.claimant_id or a.claim_id == b.claim_id:
                continue
            if not graph.has_edge(a.claim_id, b.claim_id):
                graph.add_edge(a.claim_id, b.claim_id, evidence=set())
            graph.edges[a.claim_id, b.claim_id]["evidence"].update(evidence)


def build_claim_graph(edges: list[Edge], hubs: set[tuple[str, str]], cfg: dict) -> nx.Graph:
    graph = nx.Graph()
    usable = [e for e in edges if (e.link_type, e.entity_id) not in hubs]

    # Identity: claims sharing one phone or address.
    by_entity: dict[tuple[str, str], list[Edge]] = defaultdict(list)
    for e in usable:
        if e.link_type in cfg["identity_link_types"]:
            by_entity[(e.link_type, e.entity_id)].append(e)
    for key in sorted(by_entity):
        _link_group(graph, by_entity[key], cfg["identity_window_days"], [key])

    # Vendors: claims sharing the same set of `min_shared_vendors` non-hub vendors.
    vendors: dict[str, list[tuple[str, str]]] = defaultdict(list)
    first: dict[str, Edge] = {}
    for e in usable:
        if e.link_type in cfg["vendor_link_types"]:
            vendors[e.claim_id].append((e.link_type, e.entity_id))
            first.setdefault(e.claim_id, e)
    by_combo: dict[tuple[tuple[str, str], ...], list[Edge]] = defaultdict(list)
    for claim_id, keys in vendors.items():
        for combo in combinations(sorted(set(keys)), cfg["min_shared_vendors"]):
            by_combo[combo].append(first[claim_id])
    for combo in sorted(by_combo):
        _link_group(graph, by_combo[combo], cfg["window_days"], list(combo))
    return graph


# --- 3 and 4. clusters and scores ----------------------------------------------------

def ring_score(link_types: list[str], density: float, claimants: int, cfg: dict) -> float:
    """0 to 1. Strength of the evidence x how tightly linked x how many people."""
    weights = cfg["link_weights"]
    strength = min(1.0, sum(weights[lt] for lt in link_types))
    size = 0.5 + 0.5 * min(claimants, 10) / 10
    return round(strength * density * size, 3)


def detect(edges: list[Edge], cfg: dict) -> dict:
    """Return rings, members and evidence rows, plus the hubs that were ignored."""
    hubs = find_hubs(edges, cfg)
    graph = build_claim_graph(edges, hubs, cfg)
    info = {e.claim_id: e for e in sorted(edges, key=lambda e: (e.claim_id, e.link_type))}
    rings, members, evidence = [], [], []
    for component in nx.connected_components(graph):
        claims = sorted(component)
        if len(claims) < cfg["min_ring_size"]:
            continue
        ring_id = f"RING-{claims[0]}"
        oversized = len(claims) > cfg["size_cap"]
        sub = graph.subgraph(claims)
        links = sorted(
            (min(a, b), max(a, b), lt, ent)
            for a, b, data in sub.edges(data=True) for lt, ent in data["evidence"])
        times = [info[c].reported for c in claims]
        pairs = len(claims) * (len(claims) - 1) / 2
        density = round(sub.number_of_edges() / pairs, 3)
        link_types = sorted({lt for _, _, lt, _ in links})
        claimant_count = len({info[c].claimant_id for c in claims})
        score = 0.0 if oversized else ring_score(link_types, density, claimant_count, cfg)
        rings.append({
            "ring_id": ring_id, "claims": len(claims), "claimants": claimant_count,
            "entities": len({(lt, ent) for _, _, lt, ent in links}),
            "link_types": "|".join(link_types),
            "span_days": (max(times) - min(times)).days, "density": density,
            "ring_score": score, "oversized": oversized})
        members += [{"ring_id": ring_id, "claim_id": c, "claimant_id": info[c].claimant_id,
                     "report_datetime": f"{info[c].reported:%Y-%m-%d %H:%M:%S}"} for c in claims]
        evidence += [{"ring_id": ring_id, "claim_a": a, "claim_b": b, "link_type": lt,
                      "entity_id": ent} for a, b, lt, ent in links]
    rings.sort(key=lambda r: (r["oversized"], -r["ring_score"], r["ring_id"]))
    members.sort(key=lambda m: (m["ring_id"], m["claim_id"]))
    evidence.sort(key=lambda e: (e["ring_id"], e["claim_a"], e["claim_b"], e["link_type"]))
    hub_rows = [{"link_type": lt, "entity_id": ent} for lt, ent in sorted(hubs)]
    return {"rings": rings, "members": members, "evidence": evidence, "hubs": hub_rows}


def write_outputs(result: dict, out_dir: Path) -> str:
    """Write the four CSVs and return a fingerprint of their contents."""
    out_dir.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    for name, cols in (("rings", RING_COLUMNS), ("members", MEMBER_COLUMNS),
                       ("evidence", EVIDENCE_COLUMNS), ("hubs", HUB_COLUMNS)):
        path = out_dir / f"{name}.csv"
        with open(path, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=cols, lineterminator="\n")
            w.writeheader()
            w.writerows(result[name])
        digest.update(path.read_bytes())
    return digest.hexdigest()


def main() -> None:
    p = argparse.ArgumentParser(description="Detect suspected fraud rings from shared entities.")
    p.add_argument("--edges", type=Path, default=Path(".local/graph/edges.csv"))
    p.add_argument("--config", type=Path, default=Path("data/graph/config/detect_v1.yaml"))
    p.add_argument("--out", type=Path, default=Path(".local/graph/detected"))
    a = p.parse_args()
    cfg = load_config(a.config)
    result = detect(read_edges(a.edges), cfg)
    fingerprint = write_outputs(result, a.out)
    scored = [r for r in result["rings"] if not r["oversized"]]
    print(f"config {cfg['version']}: hubs ignored={len(result['hubs'])} "
          f"rings={len(scored)} oversized={len(result['rings']) - len(scored)} "
          f"evidence links={len(result['evidence'])}")
    for hub in result["hubs"]:
        if hub["link_type"] in cfg["vendor_link_types"]:
            print(f"  hub vendor: {hub['link_type']} {hub['entity_id']}")
    print(f"fingerprint {fingerprint}")


if __name__ == "__main__":
    main()
