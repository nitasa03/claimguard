"""Static checks on the BigQuery silver build (issue #14).

The SQL runs only in BigQuery, so these tests check that it stays in step with the
contract: every table and column is handled, and parents are built before children.
"""

import re
from pathlib import Path

import pytest

from data.contracts.check_file import load_contract
from data.validation.validate import _FK, _FK_TYPED

SQL = (Path(__file__).parents[1] / "data/silver/build_silver.sql").read_text()
CONTRACT = load_contract()


def _create_pos(table: str) -> int:
    pos = SQL.find(f"CREATE OR REPLACE TABLE claimguard_silver.{table}\n")
    assert pos >= 0, f"no silver table for {table}"
    return pos


def _check_block(table: str) -> str:
    """The SQL of one table's check step, from CREATE TEMP TABLE to its bronze FROM."""
    start = SQL.find(f"CREATE TEMP TABLE chk_{table} AS")
    end = SQL.find(f"FROM claimguard_bronze.{table} AS b", start)
    assert start >= 0 and end > start, f"no check step for {table}"
    return SQL[start:end]


def _select_block(table: str) -> str:
    """The SQL of one table's silver select, from CREATE OR REPLACE TABLE to its FROM."""
    start = _create_pos(table)
    end = SQL.find(f"FROM chk_{table}", start)
    assert end > start, f"no select for {table}"
    return SQL[start:end]


def _has_word(word: str, text: str) -> bool:
    return re.search(rf"\b{re.escape(word)}\b", text) is not None


@pytest.mark.parametrize("table", sorted(CONTRACT["tables"]))
def test_every_contract_table_has_a_check_and_a_silver_table(table):
    _check_block(table)
    _select_block(table)


@pytest.mark.parametrize(
    ("table", "column"),
    [(t, c["name"]) for t, spec in sorted(CONTRACT["tables"].items()) for c in spec["columns"]],
)
def test_every_contract_column_is_selected(table, column):
    assert _has_word(column, _select_block(table)), f"{table}.{column} missing from select"


@pytest.mark.parametrize(
    ("table", "column"),
    [(t, c["name"]) for t, spec in sorted(CONTRACT["tables"].items())
     for c in spec["columns"] if not c["nullable"]],
)
def test_every_required_column_has_a_null_check(table, column):
    assert f"'{column}: null'" in _check_block(table), f"{table}.{column} has no null check"


def test_parents_are_built_before_children():
    for table, spec in CONTRACT["tables"].items():
        for col in spec["columns"]:
            m = _FK.match(col.get("rule", "")) or _FK_TYPED.match(col.get("rule", ""))
            if m and m[1] != table:
                assert _create_pos(m[1]) < _create_pos(table), f"{m[1]} after {table}"


def test_word_match_ignores_longer_names():
    assert not _has_word("model", "SELECT model_year FROM t")
    assert _has_word("model", "SELECT model, model_year FROM t")


# --- PII: contract columns with pii: true must never reach silver in clear text --------

PII = [(t, c["name"]) for t, spec in sorted(CONTRACT["tables"].items())
       for c in spec["columns"] if c["pii"]]


@pytest.mark.parametrize(("table", "column"), PII)
def test_pii_column_is_hashed_or_generalized_in_silver(table, column):
    lines = [ln for ln in _select_block(table).splitlines()
             if re.search(rf"\bAS {re.escape(column)}\b", ln)]
    assert len(lines) == 1, f"{table}.{column}: expected one '... AS {column}' line"
    assert "pii_hash(" in lines[0] or "DATE_TRUNC(" in lines[0], f"{table}.{column} not masked"


@pytest.mark.parametrize("table", sorted({t for t, _ in PII}))
def test_quarantine_raw_record_hashes_pii(table):
    block = _check_block(table)
    assert "TO_JSON_STRING(b)" not in block, f"{table}: raw_record copies the raw row"
    for t, column in PII:
        if t == table:
            assert f"pii_hash(b.{column}, pepper) AS {column}" in block, f"{table}.{column}"


def test_pii_key_is_a_query_parameter_not_in_the_sql():
    assert "DECLARE pepper STRING DEFAULT @pepper;" in SQL
    assert "ASSERT LENGTH(pepper) >= 32" in SQL
    assert not re.search(r"'[0-9a-fA-F]{32,}'", SQL), "a key-like literal is in the SQL"
