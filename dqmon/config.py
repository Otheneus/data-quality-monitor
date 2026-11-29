"""Settings, read from environment variables with local-development defaults."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Quiet GX before it is imported anywhere: no progress bars, no usage analytics.
os.environ.setdefault("TQDM_DISABLE", "1")
os.environ.setdefault("GX_ANALYTICS_ENABLED", "false")


@dataclass(frozen=True)
class Settings:
    # SQLAlchemy URL of the warehouse (PostgreSQL, psycopg 3 driver).
    db_url: str = field(default_factory=lambda: os.environ.get(
        "DQ_DB_URL", "postgresql+psycopg://postgres@localhost:5432/supplychain"))
    # Raw Olist CSVs: the "source" side of the reconciliation checks.
    source_dir: Path = field(default_factory=lambda: Path(os.environ.get(
        "DQ_SOURCE_DIR", ROOT.parent / "supply-chain-kpi-dashboard" / "data" / "raw")))
    # Schema that holds the run log and results.
    results_schema: str = "dq"
    # Allowed change in a table's row count versus the previous run of the same target.
    volume_tolerance: float = 0.20
    # Optional alerting: a webhook (e.g. a Power Automate "When an HTTP request is
    # received" trigger) and/or SMTP. Nothing is sent unless these are set.
    webhook_url: str | None = field(default_factory=lambda: os.environ.get("DQ_WEBHOOK_URL"))
    smtp_host: str | None = field(default_factory=lambda: os.environ.get("DQ_SMTP_HOST"))
    smtp_port: int = field(default_factory=lambda: int(os.environ.get("DQ_SMTP_PORT", "587")))
    smtp_user: str | None = field(default_factory=lambda: os.environ.get("DQ_SMTP_USER"))
    smtp_password: str | None = field(default_factory=lambda: os.environ.get("DQ_SMTP_PASSWORD"))
    alert_to: str | None = field(default_factory=lambda: os.environ.get("DQ_ALERT_TO"))
