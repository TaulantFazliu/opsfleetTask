"""Render only verified dimensions, numeric facts and application-owned copy."""

import math
import re

STATES = {
    "Alabama",
    "Alaska",
    "Arizona",
    "Arkansas",
    "California",
    "Colorado",
    "Connecticut",
    "Delaware",
    "Florida",
    "Georgia",
    "Hawaii",
    "Idaho",
    "Illinois",
    "Indiana",
    "Iowa",
    "Kansas",
    "Kentucky",
    "Louisiana",
    "Maine",
    "Maryland",
    "Massachusetts",
    "Michigan",
    "Minnesota",
    "Mississippi",
    "Missouri",
    "Montana",
    "Nebraska",
    "Nevada",
    "New Hampshire",
    "New Jersey",
    "New Mexico",
    "New York",
    "North Carolina",
    "North Dakota",
    "Ohio",
    "Oklahoma",
    "Oregon",
    "Pennsylvania",
    "Rhode Island",
    "South Carolina",
    "South Dakota",
    "Tennessee",
    "Texas",
    "Utah",
    "Vermont",
    "Virginia",
    "Washington",
    "West Virginia",
    "Wisconsin",
    "Wyoming",
    "District of Columbia",
}


def segment(group, value, categories):
    if group == "total" and value == "All":
        return value
    if group == "state" and value in STATES:
        return value
    if group == "category" and value in categories:
        return value
    if group == "month" and re.fullmatch(r"\d{4}-\d\d", str(value)):
        return str(value)
    if group in ("customer", "product") and type(value) is int and value > 0:
        return ("Rank " if group == "customer" else "SKU ") + str(value)
    return None


def render(plan, rows, categories, client):
    columns = (
        ["revenue"]
        if plan.group == "customer"
        else ["revenue", "buyers", "orders", "units", "per_buyer", "aov"]
    )
    data = []
    for row in rows:
        name = segment(plan.group, row["segment"], categories)
        if not name:
            continue
        facts = {k: float(row[k]) for k in columns}
        if not all(math.isfinite(v) for v in facts.values()):
            raise ValueError("Invalid aggregate")
        if "buyers" in facts and facts["buyers"] < 5:
            continue
        data.append((name, facts))
    if not data:
        return None
    interval = f"{plan.start} to {plan.end} (exclusive)"
    if (plan.start, plan.end) == ("2000-01-01", "2100-01-01"):
        interval = "all available dates"
    title = f"{plan.metric} by {plan.group} | {interval}"
    if client:
        title += " | Client " + client
    lines = [title, "Complete sales (USD) | " + ", ".join(categories)]
    first, a = data[0]
    if plan.report:
        metric = plan.metric.replace("_", " ")
        value = (
            f"USD {a[plan.metric]:,.2f}"
            if plan.metric in ("revenue", "aov", "per_buyer")
            else f"{a[plan.metric]:,.0f}"
        )
        lines.append(f"Executive summary | {first} recorded {value} in {metric}.")
        if "orders" in a:
            lines.append(
                f"{first} KPIs | {a['buyers']:,.0f} buyers, {a['orders']:,.0f} orders, {a['units']:,.0f} units, USD {a['aov']:,.2f} per order."
            )
        if len(data) == 1:
            lines.append("Only one visible result. No trend can be established.")
    if plan.group == "month":
        lines.append(
            f"Revenue across {len(data)} displayed month(s): USD {sum(f['revenue'] for _, f in data):,.2f}."
        )
        if len(data) > 1:
            high = max(data, key=lambda r: r[1]["revenue"])
            low = min(data, key=lambda r: r[1]["revenue"])
            lines.append(
                f"Highest revenue: {high[0]} (USD {high[1]['revenue']:,.2f}). Lowest: {low[0]} (USD {low[1]['revenue']:,.2f})."
            )
            if len(data) == plan.limit:
                lines.append(
                    "Row limit reached. Narrow the date range to verify full coverage."
                )
    if plan.group == "state":
        lines.append("US states only.")
    if (plan.group == "product" and len(data) < len(set(plan.products))) or (
        plan.group == "state" and len(data) < len(set(plan.states))
    ):
        lines.append(
            "Incomplete comparison. Some requested segments have no publishable result."
        )
    if plan.states:
        lines.append(
            "State filter: " + ", ".join(s for s in plan.states if s in STATES)
        )
    if plan.exclude_states:
        lines.append(
            ("" if plan.group == "state" else "US customers only. ")
            + "Excluded states: "
            + ", ".join(s for s in plan.exclude_states if s in STATES)
        )
    if plan.products:
        lines.append(f"Product filter applied ({len(set(plan.products))} requested).")
    lines.append("Segment | " + " | ".join(columns))
    for name, facts in data:
        lines.append(
            name
            + " | "
            + " | ".join(
                f"{v:,.2f}" if k in ("revenue", "per_buyer", "aov") else str(int(v))
                for k, v in facts.items()
            )
        )
    if len(data) > 1:
        second, b = data[1]
        gap = a[plan.metric] - b[plan.metric]
        lines.append(f"{first} vs {second}: {plan.metric} difference {gap:+,.2f}.")
        if b[plan.metric]:
            lines[-1] += f" Change relative to {second}: {gap / b[plan.metric]:+.1%}."
        if plan.group == "month":

            def month_index(label):
                return int(label[:4]) * 12 + int(label[5:])

            if month_index(first) - month_index(second) != 1:
                lines.append(
                    "Months are not consecutive. No month-over-month trend is inferred."
                )
            elif b[plan.metric]:
                direction = (
                    "rose" if gap > 0 else "fell" if gap < 0 else "was unchanged"
                )
                lines.append(
                    f"Month over month, {plan.metric} {direction} ({gap / b[plan.metric]:+.1%})."
                )
            if plan.report:
                volume = (a["orders"] - b["orders"]) * b["aov"]
                basket = (a["aov"] - b["aov"]) * a["orders"]
                lines.append(
                    f"Revenue bridge (USD) | {volume:+,.2f} from order count at the earlier AOV and {basket:+,.2f} from basket value at the latest order count."
                )
    if "orders" in a:
        if plan.group == "product" and len(data) > 1:
            price_a, price_b = a["revenue"] / a["units"], b["revenue"] / b["units"]
            volume = (a["units"] - b["units"]) * price_b
            price = a["units"] * (price_a - price_b)
            lines.append(
                f"Revenue gap (USD): {volume:+,.2f} from unit volume at {second}'s price "
                f"and {price:+,.2f} from the difference in average selling price."
            )
        for name, f in data[:2]:
            lines.append(
                f"{name}: {f['orders'] / f['buyers']:.2f} orders/buyer x "
                f"USD {f['aov']:.2f}/order = USD {f['per_buyer']:.2f}/buyer, "
                f"USD {f['revenue'] / f['units']:.2f}/unit."
            )
        if len(data) > 1:
            driver = (
                "order frequency"
                if abs(a["orders"] / a["buyers"] - b["orders"] / b["buyers"]) * b["aov"]
                > abs(a["aov"] - b["aov"]) * a["orders"] / a["buyers"]
                else "basket value"
            )
            if abs(a["per_buyer"] - b["per_buyer"]) > 0.005:
                lines.append(
                    f"The larger contribution to the spend/buyer gap is {driver}."
                )
    lines.append(
        "Descriptive only. Small groups are suppressed. Results may be partial or limited."
    )
    if plan.report:
        if plan.group == "customer":
            action = "Measure repeat purchase across the whole cohort before testing a loyalty offer."
        elif plan.group == "product":
            action = f"Check stock and discount history for {first} before adjusting inventory."
        elif plan.group == "month":
            action = f"Check whether {first} is complete and compare with the same month last year."
        elif len(data) > 1:
            action = f"Audit product mix and promotions in {first} and {second} before changing spend."
        else:
            action = "Break sales down by month and compare with the preceding period."
        period = "Next-period actions"
        if plan.start[5:] in ("01-01", "04-01", "07-01", "10-01"):
            from datetime import date

            if 90 <= (
                date.fromisoformat(plan.end) - date.fromisoformat(plan.start)
            ).days <= 92 and plan.end.endswith("-01"):
                period += f" | Q{(int(plan.end[5:7]) - 1) // 3 + 1} {plan.end[:4]}"
        lines.append(
            "Confidence in causes is low. These aggregates do not measure promotion exposure or stock availability."
        )
        pilot = (
            "Test a basket-building offer"
            if plan.group == "state"
            else "Test a targeted promotion"
        )
        if (
            plan.group == "month"
            and len(data) > 1
            and abs(basket) + abs(volume) > 0.005
        ):
            if abs(basket) >= abs(volume):
                action += " Check whether unit prices or units per order explain the basket change."
                pilot = "Test a bundle offer"
            else:
                action += " Separate changes in buyer count from repeat orders."
                pilot = "Test a repeat-purchase incentive"
        lines += [
            period,
            "1. Analytics, week 1: " + action,
            f"2. Commercial team, week 2: {pilot} against a holdout. Review {plan.metric} and margin before scaling.",
        ]
    return "\n".join(lines)
