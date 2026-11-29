"""Command line.

  python -m dqmon init                    create the dq schema (idempotent)
  python -m dqmon run [--target dw]       run every check, store results, alert on failure
  python -m dqmon seed-test               build dw_seeded with 12 known defects, run, verify all are caught
  python -m dqmon catalog                 list the checks

Exit code: 0 all passed, 1 a check failed, 2 a check errored.
"""
from __future__ import annotations

import argparse
import sys
from collections import Counter

from . import config  # noqa: F401
from .config import Settings


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="dqmon")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init")
    r = sub.add_parser("run")
    r.add_argument("--target", default="dw")
    r.add_argument("--triggered-by", default="manual")
    r.add_argument("--no-alert", action="store_true")
    sub.add_parser("seed-test")
    sub.add_parser("catalog")
    a = ap.parse_args(argv)
    s = Settings()

    if a.cmd == "catalog":
        from .suite import CHECKS
        for c in CHECKS:
            print(f"{c.category:15s} {c.severity:9s} {c.id:55s} {c.description}")
        print(f"\n{len(CHECKS)} checks on {len({c.table for c in CHECKS})} tables: "
              + ", ".join(f"{k} {v}" for k, v in Counter(c.category for c in CHECKS).most_common()))
        return 0

    from sqlalchemy import create_engine
    from .runner import init_schema, run

    if a.cmd == "init":
        init_schema(create_engine(s.db_url))
        print("dq schema ready")
        return 0

    if a.cmd == "run":
        run_id, outcomes = run(a.target, s, a.triggered_by)
        st = Counter(o.status for o in outcomes)
        print(f"run {run_id} on {a.target}: {len(outcomes)} checks - " + ", ".join(f"{v} {k}" for k, v in st.items()))
        if not a.no_alert:
            from .alert import build_payload, send
            used = send(build_payload(a.target, run_id, outcomes), s)
            if used:
                print("alert sent via " + ", ".join(used))
        return 2 if st["error"] else (1 if st["failed"] else 0)

    if a.cmd == "seed-test":
        from .seed import ISSUES, TARGET, seed, verify
        init_schema(create_engine(s.db_url))
        for issue_id, n in seed(s.db_url):
            print(f"seeded {issue_id}: {n} rows")
        run_id, outcomes = run(TARGET, s, "seed-test")
        failed = {o.check.id for o in outcomes if o.status == "failed"}
        results = verify(s.db_url, run_id, failed)
        print()
        for issue, hit, ok in results:
            print(f"{'CAUGHT' if ok else 'MISSED'}  {issue.id}  {issue.description}")
        expected = {c for i in ISSUES for c in i.expected_checks}
        extra = sorted(failed - expected)
        caught = sum(ok for _, _, ok in results)
        print(f"\n{caught}/{len(ISSUES)} seeded issues caught in run {run_id}; "
              f"{len(failed)} checks failed ({len(extra)} as knock-on effects: {', '.join(extra) or '-'})")
        return 0 if caught == len(ISSUES) else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
