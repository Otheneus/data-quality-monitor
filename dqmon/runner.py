"""Run the check catalog against one target schema and store the results."""
from __future__ import annotations

import json
import time
import warnings
from collections import defaultdict
from dataclasses import dataclass

from . import config  # noqa: F401  (sets GX environment defaults before import)
import great_expectations as gx
from great_expectations.data_context.types.base import ProgressBarsConfig
from sqlalchemy import create_engine, text

from .config import ROOT, Settings
from .source import profile
from .suite import CHECKS, TABLES, Check, Ctx

# GX 1.x prefers the schema in the connection string; one datasource serves any target schema here.
warnings.filterwarnings("ignore", message="`schema_name` is deprecated")


@dataclass
class Outcome:
    check: Check
    status: str
    expectation: str
    unexpected_count: int | None = None
    element_count: int | None = None
    observed: str | None = None
    expected: str | None = None
    sample: str | None = None
    duration_ms: int = 0


def init_schema(engine) -> None:
    with engine.begin() as con:
        con.exec_driver_sql((ROOT / "sql" / "dq_schema.sql").read_text())


def _baseline(con, target: str) -> dict[str, int]:
    rows = con.execute(text("""
        SELECT p.table_name, p.row_count FROM dq.table_profile p
        WHERE p.run_id = (SELECT max(run_id) FROM dq.run
                          WHERE target_schema = :t AND finished_at IS NOT NULL)"""), {"t": target})
    return {t: n for t, n in rows}


def _expected_text(cfg: dict) -> str | None:
    keep = {k: v for k, v in cfg.items() if k in (
        "min_value", "max_value", "value", "value_set", "column_list", "unexpected_rows_query")}
    if "value_set" in keep:
        keep["value_set"] = sorted(map(str, keep["value_set"]))
    return json.dumps(keep, default=str) if keep else None


def _outcome(check: Check, res, ms: int) -> Outcome:
    cfg = res.expectation_config
    o = Outcome(check, "passed" if res.success else "failed", cfg.type, duration_ms=ms,
                expected=_expected_text(cfg.kwargs))
    if res.exception_info and res.exception_info.get("raised_exception"):
        o.status = "error"
        o.observed = (res.exception_info.get("exception_message") or "")[:500]
        return o
    r = res.result or {}
    o.element_count = r.get("element_count")
    if "unexpected_count" in r:
        o.unexpected_count = int(r["unexpected_count"])
        o.sample = json.dumps(r.get("partial_unexpected_list", [])[:5], default=str)
    obs = r.get("observed_value")
    if obs is not None:
        o.observed = str(obs)
        if cfg.type == "unexpected_rows_expectation":
            o.unexpected_count = int(obs)
            rows = (r.get("details") or {}).get("unexpected_rows") or []
            o.sample = json.dumps(rows[:3], default=str)[:2000]
        elif isinstance(obs, (int, float)):
            lo, hi = cfg.kwargs.get("min_value"), cfg.kwargs.get("max_value")
            target = cfg.kwargs.get("value")
            if target is not None:
                o.unexpected_count = int(abs(obs - target))
            elif not res.success and lo is not None and hi is not None:
                o.unexpected_count = int(round(max(lo - obs, obs - hi, 0)))
    return o


def run(target: str, settings: Settings | None = None, triggered_by: str = "manual",
        quiet: bool = False) -> tuple[int, list[Outcome]]:
    s = settings or Settings()
    engine = create_engine(s.db_url)
    init_schema(engine)
    src = profile(s.source_dir)

    with engine.begin() as con:
        run_id = con.execute(text(
            "INSERT INTO dq.run (target_schema, started_at, triggered_by, gx_version) "
            "VALUES (:t, now(), :by, :v) RETURNING run_id"),
            {"t": target, "by": triggered_by, "v": gx.__version__}).scalar_one()
        baseline = _baseline(con, target)
        counts = {t: con.execute(text(f'SELECT count(*) FROM "{target}"."{t}"')).scalar_one() for t in TABLES}

    ctx_gx = gx.get_context(mode="ephemeral")
    ctx_gx.variables.progress_bars = ProgressBarsConfig(globally=False, metric_calculations=False)
    ds = ctx_gx.data_sources.add_postgres("warehouse", connection_string=s.db_url)
    c = Ctx(target, src, baseline, s.volume_tolerance)

    by_table: dict[str, list[Check]] = defaultdict(list)
    for chk in CHECKS:
        by_table[chk.table].append(chk)

    outcomes: list[Outcome] = []
    for table, checks in by_table.items():
        batch = ds.add_table_asset(table, table_name=table, schema_name=target) \
                  .add_batch_definition_whole_table("all").get_batch()
        for chk in checks:
            exp = chk.build(c)
            if exp is None:
                outcomes.append(Outcome(chk, "skipped", "expect_table_row_count_to_be_between",
                                        observed="no previous run to compare with"))
                continue
            t0 = time.perf_counter()
            res = batch.validate(exp, result_format={"result_format": "SUMMARY",
                                                     "partial_unexpected_count": 5})
            outcomes.append(_outcome(chk, res, int((time.perf_counter() - t0) * 1000)))
            if not quiet and outcomes[-1].status != "passed":
                o = outcomes[-1]
                print(f"  {o.status.upper():7s} {chk.id:55s} {o.unexpected_count or ''}")

    failed = sum(o.status == "failed" for o in outcomes)
    errors = sum(o.status == "error" for o in outcomes)
    status = "error" if errors else ("failed" if failed else "passed")
    with engine.begin() as con:
        con.execute(text("""
            INSERT INTO dq.check_result (run_id, check_id, target_schema, table_name, column_name, category,
                severity, description, expectation, status, unexpected_count, element_count, observed_value,
                expected_value, sample, duration_ms)
            VALUES (:run_id, :id, :t, :table, :col, :cat, :sev, :desc, :exp, :status, :unexp, :elem, :obs,
                :expd, :sample, :ms)"""),
            [dict(run_id=run_id, id=o.check.id, t=target, table=o.check.table, col=o.check.column,
                  cat=o.check.category, sev=o.check.severity, desc=o.check.description, exp=o.expectation,
                  status=o.status, unexp=o.unexpected_count, elem=o.element_count, obs=o.observed,
                  expd=o.expected, sample=o.sample, ms=o.duration_ms) for o in outcomes])
        con.execute(text("INSERT INTO dq.table_profile VALUES (:r, :t, :n)"),
                    [dict(r=run_id, t=t, n=n) for t, n in counts.items()])
        con.execute(text("""UPDATE dq.run SET finished_at = now(), checks_total = :n, checks_failed = :f,
                            checks_error = :e, status = :s WHERE run_id = :r"""),
                    dict(n=len(outcomes), f=failed, e=errors, s=status, r=run_id))
    engine.dispose()
    return run_id, outcomes
