"""Send an alert when a run has failed checks.

Two channels, both optional and off unless configured:

* DQ_WEBHOOK_URL - JSON POST. Point it at a Power Automate flow that starts with
  "When an HTTP request is received" and sends an Outlook email (see README).
* DQ_SMTP_HOST / DQ_SMTP_USER / DQ_SMTP_PASSWORD / DQ_ALERT_TO - plain SMTP email.
"""
from __future__ import annotations

import json
import smtplib
import urllib.request
from email.message import EmailMessage

from .config import Settings


def build_payload(target: str, run_id: int, outcomes) -> dict | None:
    bad = [o for o in outcomes if o.status in ("failed", "error")]
    if not bad:
        return None
    return {
        "run_id": run_id,
        "target_schema": target,
        "checks_total": len(outcomes),
        "checks_failed": sum(o.status == "failed" for o in outcomes),
        "checks_error": sum(o.status == "error" for o in outcomes),
        "critical_failed": sum(o.check.severity == "critical" for o in bad),
        "failures": [{"check_id": o.check.id, "category": o.check.category, "severity": o.check.severity,
                      "status": o.status, "unexpected_count": o.unexpected_count,
                      "description": o.check.description} for o in bad],
    }


def _text(p: dict) -> str:
    lines = [f"Data-quality run {p['run_id']} on '{p['target_schema']}': "
             f"{p['checks_failed']} failed, {p['checks_error']} errors out of {p['checks_total']} checks.", ""]
    lines += [f"- [{f['severity']}] {f['check_id']}: {f['description']} ({f['unexpected_count']} rows)"
              for f in p["failures"]]
    return "\n".join(lines)


def send(payload: dict | None, s: Settings | None = None) -> list[str]:
    """Returns the channels used (empty when nothing is configured or nothing failed)."""
    s = s or Settings()
    if payload is None:
        return []
    used = []
    if s.webhook_url:
        req = urllib.request.Request(s.webhook_url, data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=30).read()
        used.append("webhook")
    if s.smtp_host and s.alert_to:
        msg = EmailMessage()
        msg["Subject"] = f"[data-quality] {payload['checks_failed']} checks failed on {payload['target_schema']}"
        msg["From"] = s.smtp_user or "dq-monitor@localhost"
        msg["To"] = s.alert_to
        msg.set_content(_text(payload))
        with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=30) as smtp:
            smtp.starttls()
            if s.smtp_user:
                smtp.login(s.smtp_user, s.smtp_password or "")
            smtp.send_message(msg)
        used.append("smtp")
    return used
