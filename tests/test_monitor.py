"""Unit tests for the catalog, and an integration test against a live warehouse.

The integration tests need the PostgreSQL warehouse from supply-chain-kpi-dashboard
and the raw Olist CSVs; they are skipped when either is missing.
"""
from __future__ import annotations

import pytest

from dqmon import alert
from dqmon.config import Settings
from dqmon.runner import Outcome
from dqmon.seed import ISSUES
from dqmon.suite import CHECKS, TABLES

CATEGORIES = {"completeness", "uniqueness", "validity", "referential", "consistency", "reconciliation", "volume"}


def test_check_ids_unique_and_well_formed():
    ids = [c.id for c in CHECKS]
    assert len(ids) == len(set(ids))
    for c in CHECKS:
        assert c.table in TABLES
        assert c.category in CATEGORIES
        assert c.severity in {"critical", "warning"}
        assert c.id.startswith(c.table + ".")


def test_every_table_has_pk_and_volume_checks():
    for t in TABLES:
        cats = {c.category for c in CHECKS if c.table == t}
        assert {"uniqueness", "completeness", "volume"} <= cats, t


def test_every_fact_foreign_key_is_checked():
    fks = {c.id for c in CHECKS if c.category == "referential"}
    for col, dim in [("order_date_key", "dim_date"), ("customer_key", "dim_customer"),
                     ("region_key", "dim_region"), ("product_key", "dim_product"), ("seller_key", "dim_seller")]:
        assert f"fact_orders.{col}.fk_{dim}" in fks


def test_seeded_issues_reference_existing_checks():
    ids = {c.id for c in CHECKS}
    assert len(ISSUES) == len({i.id for i in ISSUES})
    for issue in ISSUES:
        assert issue.expected_checks and set(issue.expected_checks) <= ids, issue.id


def test_alert_payload_only_on_failure():
    chk = CHECKS[0]
    ok = [Outcome(chk, "passed", "x")]
    assert alert.build_payload("dw", 1, ok) is None
    bad = ok + [Outcome(CHECKS[1], "failed", "x", unexpected_count=3)]
    p = alert.build_payload("dw", 1, bad)
    assert p["checks_failed"] == 1 and p["failures"][0]["check_id"] == CHECKS[1].id
    assert alert.send(None) == []


# ---------------------------------------------------------------- integration
def _warehouse_available() -> bool:
    s = Settings()
    if not (s.source_dir / "olist_orders_dataset.csv").exists():
        return False
    try:
        from sqlalchemy import create_engine, text
        with create_engine(s.db_url).connect() as con:
            return con.execute(text("SELECT to_regclass('dw.fact_orders') IS NOT NULL")).scalar()
    except Exception:
        return False


live = pytest.mark.skipif(not _warehouse_available(), reason="warehouse or raw CSVs not available")


@live
def test_clean_warehouse_passes():
    from dqmon.runner import run
    _, outcomes = run("dw", triggered_by="test", quiet=True)
    bad = [o.check.id for o in outcomes if o.status in ("failed", "error")]
    assert bad == []


@live
def test_every_seeded_issue_is_caught():
    from dqmon.runner import run
    from dqmon.seed import TARGET, seed, verify
    s = Settings()
    seed(s.db_url)
    run_id, outcomes = run(TARGET, s, "test", quiet=True)
    assert not [o for o in outcomes if o.status == "error"]
    failed = {o.check.id for o in outcomes if o.status == "failed"}
    missed = [i.id for i, _, ok in verify(s.db_url, run_id, failed) if not ok]
    assert missed == []
