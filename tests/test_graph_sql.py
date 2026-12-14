"""Static checks on the ring-graph edge build (issue #23).

The SQL runs only in BigQuery, so these tests read it as text: it must use silver only,
never read outcomes or planted truth, filter by the scoring time, and build exactly the
ring-link types defined in the ontology.
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
SQL = (ROOT / "data/graph/build_edges.sql").read_text()
CHECK_SQL = (ROOT / "data/graph/graph_check.sql").read_text()
ONTOLOGY = ROOT / "docs/design/ontology.md"
LINK_TYPES = {"tow", "repair_shop", "clinic", "phone", "address"}


def _code(sql: str) -> str:
    """The SQL without -- comments, so words in comments do not count."""
    return "\n".join(line.split("--")[0] for line in sql.splitlines())


CODE = _code(SQL)


def test_builds_the_gold_edge_table():
    assert "CREATE OR REPLACE TABLE claimguard_gold.claim_entity_edges" in CODE


def test_reads_silver_only():
    sources = set(re.findall(r"\b(?:FROM|JOIN)\s+(claimguard_\w+)\.", CODE))
    assert sources == {"claimguard_silver"}


@pytest.mark.parametrize("word", ["fraud_label", "status", "planted", "truth", "bronze"])
def test_never_reads_outcomes_or_truth(word):
    assert not re.search(rf"\b{word}\b", CODE), f"build_edges.sql uses {word}"


def test_scoring_time_is_required_and_filters_claims():
    assert "DECLARE scoring_time TIMESTAMP DEFAULT @scoring_time;" in CODE
    assert "ASSERT scoring_time IS NOT NULL" in CODE
    assert "WHERE report_datetime < scoring_time" in CODE


def test_builds_exactly_the_ring_link_types():
    assert set(re.findall(r"'(\w+)' AS link_type", CODE)) == LINK_TYPES


def test_check_query_covers_leakage_and_determinism():
    code = _code(CHECK_SQL)
    for name in ["leaking_rows", "orphan_claims", "vendor_type_mismatch", "duplicate_edges"]:
        assert f"'{name}'" in code
    assert "FARM_FINGERPRINT" in code


def test_link_types_match_the_ontology():
    if not ONTOLOGY.exists():
        pytest.skip("docs/design/ontology.md not added yet")
    text = ONTOLOGY.read_text()
    section = text.split("## Ring links", 1)[1].split("\n## ", 1)[0]
    ontology_types = set(re.findall(r"^\| `(\w+)` \|", section, flags=re.MULTILINE))
    assert ontology_types == LINK_TYPES
