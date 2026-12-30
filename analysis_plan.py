"""The only language the planner can speak. No free-form SQL or report text."""

import re
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Plan(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    intent: Literal["analysis", "schema", "reject", "clarify"] = "analysis"
    group: Literal["total", "month", "state", "product", "category", "customer"] = (
        "total"
    )
    metric: Literal["revenue", "buyers", "orders", "units", "per_buyer", "aov"] = (
        "revenue"
    )
    start: str = "2000-01-01"
    end: str = "2100-01-01"
    states: list[str] = Field(default_factory=list, max_length=6)
    exclude_states: list[str] = Field(default_factory=list, max_length=6)
    products: list[int] = Field(default_factory=list, max_length=10)
    limit: int = Field(default=10, ge=1, le=50)
    report: bool = False

    @model_validator(mode="after")
    def validate_filters(self):
        if not all(re.fullmatch(r"\d{4}-\d\d-\d\d", d) for d in (self.start, self.end)):
            raise ValueError("Use ISO dates")
        if date.fromisoformat(self.start) >= date.fromisoformat(self.end):
            raise ValueError("Invalid interval")
        if any(not re.fullmatch("[A-Za-z -]{2,35}", s) for s in self.states + self.exclude_states):
            raise ValueError("Invalid region")
        if {s.lower() for s in self.states} & {s.lower() for s in self.exclude_states}:
            raise ValueError("Contradictory regions")
        if any(not 0 < i <= 2147483647 for i in self.products):
            raise ValueError("Invalid product")
        if self.group == "customer" and (
            self.states
            or self.exclude_states
            or self.products
            or self.metric != "revenue"
        ):
            raise ValueError("Restricted ranking")
        return self


DATASET = "bigquery-public-data.thelook_ecommerce"
DIM = {
    "state": "u.state",
    "product": "p.id",
    "month": "SUBSTR(CAST(DATE(o.created_at) AS STRING),1,7)",
    "category": "p.category",
    "customer": "o.user_id",
    "total": "'All'",
}


def compile_query(plan, categories, *, demo=False, repair=False):
    if not categories:
        raise ValueError("Missing entitlement")
    params = {"start": plan.start, "end": plan.end}

    def bind(prefix, values):
        keys = [prefix + str(i) for i in range(len(values))]
        params.update(zip(keys, values))
        return ", ".join("@" + k for k in keys)

    filters = [
        "p.category IN (" + bind("cat", categories) + ")",
        "DATE(o.created_at) >= DATE(@start)",
        "DATE(o.created_at) < DATE(@end)",
        "i.status = 'Complete'",
        "o.status = 'Complete'",
    ]
    if plan.states or plan.exclude_states or plan.group == "state":
        filters.append("u.country = 'United States'")
    if plan.states:
        filters.append(
            "LOWER(u.state) IN ("
            + bind("region", [s.lower() for s in plan.states])
            + ")"
        )
    if plan.exclude_states:
        filters.append(
            "LOWER(u.state) NOT IN ("
            + bind("without", [s.lower() for s in plan.exclude_states])
            + ")"
        )
    if plan.products:
        filters.append("p.id IN (" + bind("sku", plan.products) + ")")
    prefix = "" if demo else DATASET + "."
    dim = DIM[plan.group].replace("AS STRING", "AS TEXT") if demo else DIM[plan.group]
    # Alternate grouping syntax for a failed validation. Keep every policy predicate.
    group = dim if repair and plan.group != "total" else ("segment" if repair else "1")
    base = f"""
    SELECT {dim} AS segment, SUM(i.sale_price) AS revenue,
           COUNT(DISTINCT o.user_id) AS buyers, COUNT(DISTINCT o.order_id) AS orders,
           COUNT(*) AS units, SUM(i.sale_price)/COUNT(DISTINCT o.user_id) AS per_buyer,
           SUM(i.sale_price)/COUNT(DISTINCT o.order_id) AS aov
    FROM `{prefix}order_items` i
    JOIN `{prefix}orders` o ON o.order_id=i.order_id AND o.user_id=i.user_id
    JOIN `{prefix}products` p ON p.id=i.product_id
    JOIN `{prefix}users` u ON u.id=o.user_id
    WHERE {" AND ".join(filters)}
    GROUP BY {group}"""
    if plan.group == "customer":
        return (
            f"""WITH sales AS ({base}), ranked AS (
            SELECT ROW_NUMBER() OVER (ORDER BY revenue DESC, segment) AS segment,
                   ROUND(revenue, 0) AS revenue, COUNT(*) OVER () AS cohort FROM sales)
            SELECT segment, revenue FROM ranked WHERE cohort >= 10 ORDER BY segment LIMIT {plan.limit}""",
            params,
        )
    order = "segment DESC" if plan.group == "month" else f"{plan.metric} DESC, segment"
    return (
        f"WITH sales AS ({base}) SELECT * FROM sales WHERE buyers >= 5 ORDER BY {order} LIMIT {plan.limit}",
        params,
    )
