"""The check catalog for the supply-chain star schema.

Each Check builds one Great Expectations expectation. Column-level rules use GX's
built-in expectations; rules that need another table (orphan keys, cross-table
consistency) use UnexpectedRowsExpectation with a SQL query, where {batch} is the
table under test and {s} the schema being checked.

Categories
    completeness    required columns are populated
    uniqueness      primary and natural keys are unique
    validity        values are inside their allowed range or set
    referential     every foreign key points at an existing dimension row
    consistency     rules across columns or tables hold
    reconciliation  warehouse matches the source system (counts and sums)
    volume          row counts did not jump or drop versus the previous run
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import great_expectations as gx

from .source import SourceProfile

E = gx.expectations


@dataclass(frozen=True)
class Ctx:
    schema: str
    source: SourceProfile
    baseline: dict[str, int]          # table -> row count at the previous run (may be empty)
    volume_tolerance: float


@dataclass(frozen=True)
class Check:
    id: str
    table: str
    category: str
    severity: str                      # critical | warning
    description: str
    build: Callable[[Ctx], "gx.expectations.Expectation | None"]
    column: str | None = None


CHECKS: list[Check] = []


def add(id_, table, category, description, build, column=None, severity="critical"):
    CHECKS.append(Check(id_, table, category, severity, description, build, column))


def sql(query: str):
    """UnexpectedRowsExpectation factory; the query returns the offending rows."""
    return lambda c: E.UnexpectedRowsExpectation(
        unexpected_rows_query=query.replace("{s}", c.schema), catch_exceptions=True)


# ------------------------------------------------------------------ helpers
def pk(table, col):
    add(f"{table}.{col}.not_null", table, "completeness", f"{col} (primary key) is never null",
        lambda c, col=col: E.ExpectColumnValuesToNotBeNull(column=col, catch_exceptions=True), col)
    add(f"{table}.{col}.unique", table, "uniqueness", f"{col} (primary key) is unique",
        lambda c, col=col: E.ExpectColumnValuesToBeUnique(column=col, catch_exceptions=True), col)


def natural_key(table, cols: list[str]):
    name = "+".join(cols)
    if len(cols) == 1:
        b = lambda c: E.ExpectColumnValuesToBeUnique(column=cols[0], catch_exceptions=True)
    else:
        b = lambda c: E.ExpectCompoundColumnsToBeUnique(column_list=cols, catch_exceptions=True)
    add(f"{table}.{name}.unique", table, "uniqueness", f"natural key ({', '.join(cols)}) is unique", b, name)


def not_null(table, cols: list[str]):
    for col in cols:
        add(f"{table}.{col}.not_null", table, "completeness", f"{col} is never null",
            lambda c, col=col: E.ExpectColumnValuesToNotBeNull(column=col, catch_exceptions=True), col)


def fk(table, col, dim, dim_col=None):
    dim_col = dim_col or col
    add(f"{table}.{col}.fk_{dim}", table, "referential", f"every non-null {col} exists in {dim}",
        sql(f"SELECT f.* FROM {{batch}} f LEFT JOIN {{s}}.{dim} d ON d.{dim_col} = f.{col} "
            f"WHERE f.{col} IS NOT NULL AND d.{dim_col} IS NULL"), col)


def between(table, col, lo, hi, desc=None, severity="critical"):
    add(f"{table}.{col}.range", table, "validity", desc or f"{col} between {lo} and {hi}",
        lambda c: E.ExpectColumnValuesToBeBetween(column=col, min_value=lo, max_value=hi,
                                                  catch_exceptions=True), col, severity)


def in_set(table, col, values, desc=None):
    add(f"{table}.{col}.in_set", table, "validity", desc or f"{col} in {sorted(values)}",
        lambda c: E.ExpectColumnValuesToBeInSet(column=col, value_set=list(values),
                                                catch_exceptions=True), col)


def volume(table):
    def build(c: Ctx):
        prev = c.baseline.get(table)
        if not prev:
            return None                       # first run of this target: nothing to compare with
        tol = c.volume_tolerance
        return E.ExpectTableRowCountToBeBetween(min_value=int(prev * (1 - tol)),
                                                max_value=int(prev * (1 + tol)) + 1, catch_exceptions=True)
    add(f"{table}.row_count.volume", table, "volume", "row count within ±20% of the previous run",
        build, severity="warning")


# ------------------------------------------------------------------ dimensions
pk("dim_date", "date_key")
natural_key("dim_date", ["date"])
between("dim_date", "month", 1, 12)
in_set("dim_date", "in_reporting_window", {0, 1})
add("dim_date.date_key.matches_date", "dim_date", "consistency", "date_key equals yyyymmdd of date",
    sql("SELECT * FROM {batch} WHERE date_key <> to_char(date, 'YYYYMMDD')::int"), "date_key")

pk("dim_region", "region_key")
natural_key("dim_region", ["state_code"])
between("dim_region", "latitude", -34, 6, "state centroid latitude inside Brazil")
between("dim_region", "longitude", -74, -34, "state centroid longitude inside Brazil")
add("dim_region.row_count.27_states", "dim_region", "completeness", "all 27 Brazilian states present",
    lambda c: E.ExpectTableRowCountToEqual(value=27, catch_exceptions=True))

pk("dim_customer", "customer_key")
natural_key("dim_customer", ["customer_unique_id"])
not_null("dim_customer", ["city", "state_code", "region_key"])
fk("dim_customer", "region_key", "dim_region")

pk("dim_seller", "seller_key")
natural_key("dim_seller", ["seller_id"])
not_null("dim_seller", ["state_code"])

pk("dim_category", "category_key")
natural_key("dim_category", ["category_en"])
between("dim_category", "cost_ratio", 0.3, 0.95, "simulated cost ratio between 30% and 95%")

pk("dim_product", "product_key")
natural_key("dim_product", ["product_id"])
fk("dim_product", "category_key", "dim_category")
between("dim_product", "weight_g", 1, 100_000, "product weight between 1 g and 100 kg")

# ------------------------------------------------------------------ fact_orders
F = "fact_orders"
pk(F, "order_line_key")
natural_key(F, ["order_id", "line_number"])
not_null(F, ["order_date_key", "customer_key", "region_key", "product_key", "seller_key", "unit_price", "freight"])
fk(F, "order_date_key", "dim_date", "date_key")
fk(F, "shipping_limit_date_key", "dim_date", "date_key")
fk(F, "customer_key", "dim_customer")
fk(F, "region_key", "dim_region")
fk(F, "product_key", "dim_product")
fk(F, "seller_key", "dim_seller")
between(F, "unit_price", 0.01, 10_000, "unit price positive and below R$ 10,000")
between(F, "freight", 0, 1_000, "freight between 0 and R$ 1,000")
in_set(F, "is_cancelled", {0, 1})
in_set(F, "order_status", {"delivered", "shipped", "canceled", "unavailable", "invoiced",
                            "processing", "approved", "created"})
add(f"{F}.est_unit_cost.lte_price", F, "consistency", "estimated unit cost does not exceed the price",
    sql("SELECT * FROM {batch} WHERE est_unit_cost > unit_price"), "est_unit_cost")
add(f"{F}.order_id.has_shipment", F, "consistency", "every order line belongs to an order in fact_shipments",
    sql("SELECT f.* FROM {batch} f LEFT JOIN {s}.fact_shipments s ON s.order_id = f.order_id "
        "WHERE s.order_id IS NULL"), "order_id")
add(f"{F}.row_count.recon", F, "reconciliation", "order lines match the source order-items file",
    lambda c: E.ExpectTableRowCountToEqual(value=c.source.order_lines, catch_exceptions=True))
add(f"{F}.unit_price.sum_recon", F, "reconciliation", "sum of prices matches the source (±R$ 0.50)",
    lambda c: E.ExpectColumnSumToBeBetween(column="unit_price", min_value=c.source.sum_price - 0.5,
                                           max_value=c.source.sum_price + 0.5, catch_exceptions=True),
    "unit_price")
add(f"{F}.freight.sum_recon", F, "reconciliation", "sum of freight matches the source (±R$ 0.50)",
    lambda c: E.ExpectColumnSumToBeBetween(column="freight", min_value=c.source.sum_freight - 0.5,
                                           max_value=c.source.sum_freight + 0.5, catch_exceptions=True),
    "freight")

# ------------------------------------------------------------------ fact_shipments
S = "fact_shipments"
pk(S, "shipment_key")
natural_key(S, ["order_id"])
not_null(S, ["order_date_key", "promised_date_key", "customer_key", "region_key", "seller_key"])
fk(S, "order_date_key", "dim_date", "date_key")
fk(S, "shipped_date_key", "dim_date", "date_key")
fk(S, "delivered_date_key", "dim_date", "date_key")
fk(S, "promised_date_key", "dim_date", "date_key")
fk(S, "customer_key", "dim_customer")
fk(S, "region_key", "dim_region")
fk(S, "seller_key", "dim_seller")
between(S, "lead_time_days", 0, 365, "lead time between 0 and 365 days")
between(S, "review_score", 1, 5, "review score on the 1-5 scale")
in_set(S, "is_delivered", {0, 1})
in_set(S, "is_on_time", {0, 1})
add(f"{S}.delivered_after_order", S, "consistency", "delivery date is not before the order date",
    sql("SELECT * FROM {batch} WHERE delivered_date_key < order_date_key"), "delivered_date_key")
add(f"{S}.is_on_time.only_if_delivered", S, "consistency",
    "is_on_time is set exactly when the order was delivered",
    sql("SELECT * FROM {batch} WHERE (is_delivered = 1) <> (is_on_time IS NOT NULL)"), "is_on_time")
add(f"{S}.goods_value.matches_lines", S, "consistency",
    "goods_value equals the sum of the order's line prices",
    sql("SELECT s.* FROM {batch} s JOIN (SELECT order_id, sum(unit_price) AS v FROM {s}.fact_orders "
        "GROUP BY order_id) o ON o.order_id = s.order_id WHERE abs(s.goods_value - o.v) > 0.01"), "goods_value")
add(f"{S}.row_count.recon", S, "reconciliation", "orders match the source orders that have items",
    lambda c: E.ExpectTableRowCountToEqual(value=c.source.orders, catch_exceptions=True))
add(f"{S}.delivered.recon", S, "reconciliation", "delivered orders match the source",
    lambda c: E.ExpectColumnSumToBeBetween(column="is_delivered", min_value=c.source.delivered_orders,
                                           max_value=c.source.delivered_orders, catch_exceptions=True),
    "is_delivered")

# ------------------------------------------------------------------ fact_inventory_snapshot
I = "fact_inventory_snapshot"
pk(I, "snapshot_key")
natural_key(I, ["snapshot_date_key", "category_key"])
fk(I, "snapshot_date_key", "dim_date", "date_key")
fk(I, "category_key", "dim_category")
between(I, "closing_stock_value", 0.01, 100_000_000, "closing stock value positive")

# ------------------------------------------------------------------ dimension reconciliation
add("dim_customer.row_count.recon", "dim_customer", "reconciliation", "customers match the source",
    lambda c: E.ExpectTableRowCountToEqual(value=c.source.customers, catch_exceptions=True))
add("dim_product.row_count.recon", "dim_product", "reconciliation", "products match the source",
    lambda c: E.ExpectTableRowCountToEqual(value=c.source.products, catch_exceptions=True))
add("dim_seller.row_count.recon", "dim_seller", "reconciliation", "sellers match the source",
    lambda c: E.ExpectTableRowCountToEqual(value=c.source.sellers, catch_exceptions=True))

# ------------------------------------------------------------------ volume
TABLES = ["dim_date", "dim_region", "dim_customer", "dim_seller", "dim_category", "dim_product",
          "fact_orders", "fact_shipments", "fact_inventory_snapshot"]
for _t in TABLES:
    volume(_t)

assert len({c.id for c in CHECKS}) == len(CHECKS), "duplicate check ids"
