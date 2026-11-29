"""Copy the warehouse into dw_seeded and inject known defects, to prove the checks work.

The copy is made with CREATE TABLE AS, so it has no primary or foreign keys - like
many real warehouses, where constraints are not enforced. Each SeededIssue lists
the checks that must fail because of it; verify() compares that list with a run.
"""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import create_engine, text

from .suite import TABLES

TARGET = "dw_seeded"


@dataclass(frozen=True)
class SeededIssue:
    id: str
    description: str
    sql: str                     # {s} = seeded schema; must change exactly `rows` rows
    rows: int
    expected_checks: tuple[str, ...]


def _date_minus(col: str, days: int) -> str:
    return f"to_char(to_date({col}::text, 'YYYYMMDD') - {days}, 'YYYYMMDD')::int"


ISSUES = [
    SeededIssue("S01", "Order lines pointing at products that do not exist (orphan product_key)",
                "UPDATE {s}.fact_orders SET product_key = 9000000 + order_line_key WHERE order_line_key IN "
                "(SELECT order_line_key FROM {s}.fact_orders ORDER BY order_line_key OFFSET 1000 LIMIT 5)",
                5, ("fact_orders.product_key.fk_dim_product",)),
    SeededIssue("S02", "Shipments for customers missing from dim_customer (orphan customer_key)",
                "UPDATE {s}.fact_shipments SET customer_key = -shipment_key WHERE shipment_key IN "
                "(SELECT shipment_key FROM {s}.fact_shipments ORDER BY shipment_key OFFSET 2000 LIMIT 3)",
                3, ("fact_shipments.customer_key.fk_dim_customer",)),
    SeededIssue("S03", "Order lines loaded twice (duplicate natural key, new surrogate key)",
                "INSERT INTO {s}.fact_orders SELECT o.order_line_key + 10000000, o.order_id, o.line_number, "
                "o.order_date_key, o.shipping_limit_date_key, o.customer_key, o.region_key, o.product_key, "
                "o.seller_key, o.order_status, o.is_cancelled, o.quantity, o.unit_price, o.freight, o.est_unit_cost "
                "FROM {s}.fact_orders o ORDER BY o.order_line_key OFFSET 3000 LIMIT 4",
                4, ("fact_orders.order_id+line_number.unique", "fact_orders.row_count.recon")),
    SeededIssue("S04", "Order lines with a missing region (NULL region_key)",
                "UPDATE {s}.fact_orders SET region_key = NULL WHERE order_line_key IN "
                "(SELECT order_line_key FROM {s}.fact_orders ORDER BY order_line_key OFFSET 4000 LIMIT 6)",
                6, ("fact_orders.region_key.not_null",)),
    SeededIssue("S05", "Negative unit prices (sign flipped in the load)",
                "UPDATE {s}.fact_orders SET unit_price = -unit_price WHERE order_line_key IN "
                "(SELECT order_line_key FROM {s}.fact_orders ORDER BY order_line_key OFFSET 5000 LIMIT 2)",
                2, ("fact_orders.unit_price.range",)),
    SeededIssue("S06", "Review scores outside the 1-5 scale",
                "UPDATE {s}.fact_shipments SET review_score = 7 WHERE shipment_key IN "
                "(SELECT shipment_key FROM {s}.fact_shipments WHERE review_score IS NOT NULL "
                "ORDER BY shipment_key OFFSET 6000 LIMIT 3)",
                3, ("fact_shipments.review_score.range",)),
    SeededIssue("S07", "Deliveries dated before the order was placed",
                "UPDATE {s}.fact_shipments SET delivered_date_key = " + _date_minus("order_date_key", 5) +
                " WHERE shipment_key IN (SELECT shipment_key FROM {s}.fact_shipments WHERE is_delivered = 1 "
                "ORDER BY shipment_key OFFSET 7000 LIMIT 2)",
                2, ("fact_shipments.delivered_after_order",)),
    SeededIssue("S08", "Shipments lost in the load (25 orders missing from the warehouse)",
                "DELETE FROM {s}.fact_shipments WHERE shipment_key IN "
                "(SELECT shipment_key FROM {s}.fact_shipments ORDER BY shipment_key OFFSET 8000 LIMIT 25)",
                25, ("fact_shipments.row_count.recon", "fact_orders.order_id.has_shipment")),
    SeededIssue("S09", "A customer loaded twice into dim_customer",
                "INSERT INTO {s}.dim_customer SELECT customer_key + 10000000, customer_unique_id, city, "
                "state_code, zip_prefix, region_key, first_order_date FROM {s}.dim_customer "
                "ORDER BY customer_key OFFSET 9000 LIMIT 1",
                1, ("dim_customer.customer_unique_id.unique", "dim_customer.row_count.recon")),
    SeededIssue("S10", "On-time flag set on orders that were never delivered",
                "UPDATE {s}.fact_shipments SET is_on_time = 1 WHERE shipment_key IN "
                "(SELECT shipment_key FROM {s}.fact_shipments WHERE is_delivered = 0 "
                "ORDER BY shipment_key LIMIT 2)",
                2, ("fact_shipments.is_on_time.only_if_delivered",)),
    SeededIssue("S11", "A price changed in the warehouse but not in the source (sum mismatch, counts equal)",
                "UPDATE {s}.fact_orders SET unit_price = unit_price + 100 WHERE order_line_key IN "
                "(SELECT order_line_key FROM {s}.fact_orders ORDER BY order_line_key OFFSET 11000 LIMIT 1)",
                1, ("fact_orders.unit_price.sum_recon", "fact_shipments.goods_value.matches_lines")),
    SeededIssue("S12", "A seller deleted from dim_seller while facts still reference it",
                "DELETE FROM {s}.dim_seller WHERE seller_key = (SELECT seller_key FROM {s}.fact_orders "
                "GROUP BY seller_key ORDER BY count(*) DESC, seller_key LIMIT 1)",
                1, ("fact_orders.seller_key.fk_dim_seller", "fact_shipments.seller_key.fk_dim_seller",
                    "dim_seller.row_count.recon")),
]


def seed(db_url: str, source_schema: str = "dw") -> list[tuple[str, int]]:
    """(Re)build dw_seeded from dw and inject every issue. Returns (issue id, rows changed)."""
    engine = create_engine(db_url)
    done = []
    with engine.begin() as con:
        con.exec_driver_sql(f"DROP SCHEMA IF EXISTS {TARGET} CASCADE; CREATE SCHEMA {TARGET};")
        for t in TABLES:
            con.exec_driver_sql(f"CREATE TABLE {TARGET}.{t} AS TABLE {source_schema}.{t}")
        for issue in ISSUES:
            n = con.execute(text(issue.sql.replace("{s}", TARGET))).rowcount
            if n != issue.rows:
                raise RuntimeError(f"{issue.id}: expected to change {issue.rows} rows, changed {n}")
            done.append((issue.id, n))
        con.exec_driver_sql("DELETE FROM dq.seeded_issue")
        con.execute(text("INSERT INTO dq.seeded_issue (issue_id, description, rows_affected, expected_checks) "
                         "VALUES (:i, :d, :n, :e)"),
                    [dict(i=x.id, d=x.description, n=x.rows, e=",".join(x.expected_checks)) for x in ISSUES])
    engine.dispose()
    return done


def verify(db_url: str, run_id: int, failed_checks: set[str]) -> list[tuple[SeededIssue, list[str], bool]]:
    """An issue is caught when every check it should trip actually failed in the run."""
    out = []
    engine = create_engine(db_url)
    with engine.begin() as con:
        for x in ISSUES:
            hit = [c for c in x.expected_checks if c in failed_checks]
            ok = len(hit) == len(x.expected_checks)
            out.append((x, hit, ok))
            con.execute(text("UPDATE dq.seeded_issue SET caught_by = :b, caught = :c, verified_run_id = :r "
                             "WHERE issue_id = :i"), dict(b=",".join(hit), c=ok, r=run_id, i=x.id))
    engine.dispose()
    return out
