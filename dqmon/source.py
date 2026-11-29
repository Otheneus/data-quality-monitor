"""Profile the source system (raw Olist CSVs) for reconciliation.

These numbers are computed independently of the warehouse load, from the raw
files, using the documented business rules of the load:

* an order line counts if its (order_id, order_item_id) is unique, its price is
  positive and its order exists in the orders file;
* an order reaches the warehouse when it has at least one such line;
* an order is "delivered" when it has a customer delivery timestamp that is not
  earlier than the purchase timestamp;
* customers are people (customer_unique_id) with at least one order.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pandas as pd


@dataclass(frozen=True)
class SourceProfile:
    order_lines: int
    orders: int
    delivered_orders: int
    customers: int
    products: int
    sellers: int
    sum_price: float
    sum_freight: float


def _read(src: Path, name: str, **kw) -> pd.DataFrame:
    return pd.read_csv(src / f"olist_{name}_dataset.csv", encoding="utf-8-sig", **kw)


def profile(src: Path) -> SourceProfile:
    if not (src / "olist_orders_dataset.csv").exists():
        raise FileNotFoundError(f"raw Olist CSVs not found in {src} (set DQ_SOURCE_DIR)")
    orders = _read(src, "orders", parse_dates=["order_purchase_timestamp", "order_delivered_customer_date"])
    orders = orders.drop_duplicates("order_id")
    items = _read(src, "order_items").drop_duplicates(["order_id", "order_item_id"])
    items = items[(items.price > 0) & items.order_id.isin(orders.order_id)]
    with_items = orders[orders.order_id.isin(items.order_id)]
    delivered = with_items.order_delivered_customer_date.notna() & (
        with_items.order_delivered_customer_date >= with_items.order_purchase_timestamp)
    customers = _read(src, "customers")
    return SourceProfile(
        order_lines=len(items),
        orders=len(with_items),
        delivered_orders=int(delivered.sum()),
        customers=int(customers[customers.customer_id.isin(orders.customer_id)].customer_unique_id.nunique()),
        products=int(_read(src, "products").product_id.nunique()),
        sellers=int(_read(src, "sellers").seller_id.nunique()),
        sum_price=round(float(items.price.sum()), 2),
        sum_freight=round(float(items.freight_value.sum()), 2),
    )
