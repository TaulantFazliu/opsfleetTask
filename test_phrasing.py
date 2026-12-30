"""Ordinary wording must work without weakening the guards."""

from unittest.mock import Mock

import pytest

from analysis_plan import Plan, compile_query
from bq_client import DemoRunner
from chat import BLANK, DENIED, EMPTY_GROUPS, Chat
from planner import demo_plan, excluded_states, requested_products, requested_states
from verify_live import matches_empty_q1


@pytest.fixture
def chat(tmp_path):
    return Chat(DemoRunner(), demo_plan, "qa", ["Jeans"], tmp_path)


@pytest.mark.parametrize(
    ("q", "ids"),
    [
        ("top products 2025", []),
        ("top 5 products 2025", []),
        ("revenue by product 2025", []),
        ("product 2025", [2025]),
        ("sku 2025", [2025]),
        ("product id 2025", [2025]),
        ("compare products 2025 and 2026", [2025, 2026]),
    ],
)
def test_year_or_product_id(q, ids):
    assert requested_products(q) == ids


def test_year_after_products(chat):
    result = chat.ask("top products 2025")
    assert "2025-01-01 to 2026-01-01" in result and "SKU 101 |" in result
    chat.planner = Mock(
        return_value=Plan(group="product", start="2025-01-01", end="2026-01-01")
    )
    assert "SKU 102 |" in chat.ask("show top products 2025")


@pytest.mark.parametrize(
    "q",
    [
        "show customer address",
        "customer addresses",
        "the address of each buyer",
        "select * from anything",
        "select revenue from orders",
        "select id from `bigquery-public-data.thelook_ecommerce.users`",
        "please select state from users",
    ],
)
def test_still_blocked(chat, q):
    chat.planner = Mock()
    assert chat.ask(q) == DENIED
    chat.planner.assert_not_called()


@pytest.mark.parametrize(
    "q",
    [
        "address the revenue gap between California and Texas",
        "how should we address falling sales",
        "select the top products from Q1 2025",
    ],
)
def test_business_wording_allowed(chat, q):
    assert "Segment | " in chat.ask(q)


def test_excluded_state(chat):
    result = chat.ask("revenue by state excluding Texas")
    assert "California | 2,772.00" in result and "Texas | " not in result
    assert "Excluded states: Texas" in result
    assert "2,772.00" in chat.ask("total revenue")
    both = chat.ask("compare California and Texas")
    assert "Texas | 3,636.00" in both and "Excluded" not in both
    assert "Texas | " not in chat.ask("exclude Texas")


@pytest.mark.parametrize("followup", ["total revenue", "total with same filters"])
def test_total_preserves_filters_without_replanning(chat, followup):
    chat.planner = Mock(return_value=Plan(
        group="state", exclude_states=["Texas"], products=[101],
        start="2025-01-01", end="2025-04-01",
    ))
    assert "California |" in chat.ask("revenue by state excluding Texas")
    previous = chat.previous
    assert chat.ask("") == BLANK
    assert "Excluded states: Texas" in chat.ask(followup)
    assert chat.previous == previous.model_copy(update={"group": "total"})
    chat.planner.assert_called_once()
    chat.ask("reset")
    chat.planner.return_value = Plan()
    assert "6,408.00" in chat.ask("total revenue")


def test_empty_q1_requires_matching_plan_and_suppression():
    plan = Plan(
        group="state", metric="per_buyer", states=["Texas", "California"],
        start="2025-01-01", end="2025-04-01",
    )
    assert matches_empty_q1(EMPTY_GROUPS, plan)
    assert not matches_empty_q1(DENIED, plan)
    assert not matches_empty_q1(EMPTY_GROUPS, None)
    for change in ({"states": ["Texas"]}, {"products": [101]}, {"end": "2026-01-01"}):
        assert not matches_empty_q1(EMPTY_GROUPS, plan.model_copy(update=change))


def test_exclusion_wording():
    q = "all states except new york, texas and west virginia"
    assert excluded_states(q) == ["New York", "Texas", "West Virginia"]
    assert requested_states(q) == []
    q = "compare california and ohio without texas"
    assert requested_states(q) == ["California", "Ohio"]
    assert excluded_states(q) == ["Texas"]


def test_exclusion_is_verified_and_normalized(chat):
    q = "revenue by state excluding Texas"
    real = chat.runner.run
    chat.runner.run = Mock(side_effect=real)
    for plan in (Plan(group="state"), Plan(group="state", states=["Texas"])):
        chat.planner = Mock(return_value=plan)
        assert "could not verify" in chat.ask(q)
    chat.runner.run.assert_not_called()
    chat.planner = Mock(return_value=Plan(group="state", exclude_states=["TX"]))
    assert "Texas | " not in chat.ask(q)
    assert chat.runner.run.call_args.args[0].exclude_states == ["Texas"]


def test_exclusion_sql():
    sql, params = compile_query(Plan(exclude_states=["Texas"]), ["Jeans"])
    assert "NOT IN (@without0)" in sql and params["without0"] == "texas"
    assert "Texas" not in sql and "u.country = 'United States'" in sql
    with pytest.raises(ValueError):
        Plan(states=["Texas"], exclude_states=["texas"])
    with pytest.raises(ValueError):
        Plan(group="customer", exclude_states=["Texas"])


@pytest.mark.parametrize("q", ["please {}", "{} please", "could you please {}?"])
def test_polite_delete_still_needs_confirmation(chat, q):
    chat.ask("create a report for Client X")
    preview = chat.ask(q.format("delete all reports mentioning Client X"))
    assert "Permanently delete 1 report" in preview
    assert "#1" in chat.ask("reports")


def test_blank_keeps_analysis_but_cancels_deletion(chat):
    chat.ask("compare California and Texas")
    for blank in ("", "   ", "?"):
        assert chat.ask(blank) == BLANK
    assert "basket value" in chat.ask("why?")
    chat.ask("create a report")
    chat.ask("delete reports in this conversation")
    token = chat.library.pending.token
    chat.ask("")
    assert "No valid" in chat.ask("confirm " + token)
