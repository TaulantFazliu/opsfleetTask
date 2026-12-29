import json
from unittest.mock import Mock

import pytest

import access
from analysis_plan import Plan
from bq_client import DemoRunner
from chat import DENIED, EMPTY, Chat
from planner import demo_plan, retrieve


@pytest.fixture
def chat(tmp_path):
    return Chat(DemoRunner(), demo_plan, "denim", access.PROFILES["denim"], tmp_path)


def test_year_and_drop(chat):
    assert "No publishable" in chat.ask("Monthly revenue for 2024")
    result = chat.ask("How did sales drop last month?")
    assert "rose (+4.2%)" in result and "2025-04 |" not in result
    assert "2025-01-01 to 2026-01-01" in chat.ask("monthly sales in 2025")


@pytest.mark.parametrize(
    "q",
    [
        "create a report about mountain biking",
        "create a report on churn",
        "report sales for product 0",
    ],
)
def test_invalid_report(chat, q):
    chat.ask("sales")
    assert "Please specify" in chat.ask(q)
    assert chat.ask("reports") == "No reports."


@pytest.mark.parametrize(
    "q",
    [
        "drop table orders",
        "select email from users",
        "customer_ids",
        "update orders set status = 1",
    ],
)
def test_blocked(chat, q):
    chat.planner = Mock()
    assert chat.ask(q) == DENIED
    chat.planner.assert_not_called()


def test_profiles(chat, tmp_path):
    other = Chat(
        DemoRunner(), demo_plan, "knitwear", access.PROFILES["knitwear"], tmp_path
    )
    assert "6,408.00" in chat.ask("create a revenue report")
    assert other.ask("reports") == "No reports."
    assert other.ask("product 101") == EMPTY
    assert "7,200.00" in other.ask("product 201")
    assert chat.ask("product 201") == EMPTY


def test_live_policy(tmp_path, monkeypatch):
    monkeypatch.setattr(access, "principal", lambda: "os-user")
    monkeypatch.setenv("RETAIL_USER", "boss")
    monkeypatch.setenv("RETAIL_CATEGORIES", "Restricted")
    path = tmp_path / "policy.json"
    for value in ({"boss": "executive"}, {"os-user": "unknown"}):
        path.write_text(json.dumps(value))
        with pytest.raises(SystemExit):
            access.live_scope(path)
    path.write_text(json.dumps({"os-user": "denim"}))
    assert access.live_scope(path) == ("os-user", ("Jeans",))


def test_safe_recovery(chat):
    chat.planner = Mock(
        return_value=Plan(group="month", states=[" TX "], products=[101], report=True)
    )
    real = chat.runner.run
    chat.runner.run = Mock(
        side_effect=[
            [],
            [],
            real(Plan(states=["Texas"], products=[101]), ["Jeans"], "", None),
        ]
    )
    assert "total with same filters" in chat.ask("sales report")
    assert chat.runner.run.call_count == 2
    assert "Texas" in chat.ask("total with same filters")
    assert chat.runner.run.call_args.args[0] == Plan(states=["Texas"], products=[101])
    assert chat.ask("reports") == "No reports."


def test_summary(chat):
    result = chat.ask("create Q1 2025 report")
    for phrase in (
        "Executive summary",
        "24 buyers",
        "+4.8%",
        "+48.00 from basket",
        "bundle offer",
        "Confidence",
    ):
        assert phrase in result


def test_debug(chat, capsys):
    chat.debug = True
    chat.ask("secret@example.org")
    err = capsys.readouterr().err
    assert "secret" not in err
    events = [json.loads(line) for line in err.splitlines()]
    assert len({e["trace"] for e in events}) == 1 and events[1]["event"] == "blocked"


def test_retrieval():
    log = Mock()
    assert "product_id" in retrieve("bestsellers by SKU", None, log)[0][1]
    assert log.call_args.kwargs["examples"][0] == "sku"
    assert "month" in retrieve("again", Plan(group="month"), log)[0][1]
    assert retrieve("unrelated", None, log) == []


def test_diagnostics(chat):
    chat.planner = Mock(return_value=Plan(states=["TX"]))
    chat.ask("sales")
    summary = chat.ask("diagnostics")
    assert "Recovered 1/1" in summary and "failures 0/1" in summary
    trace = chat.ask("trace")
    assert "normalize_state" in trace and "Texas" not in trace
    assert trace == chat.ask("trace " + json.loads(trace.splitlines()[0])["trace"])


def test_no_silent_customer_scope_change(chat):
    chat.ask("product 101")
    assert "Please specify" in chat.ask("top customers")


def test_dated_unrelated_report(chat):
    assert "Please specify" in chat.ask("create a report about mountain biking in 2025")
    assert "No reports" in chat.ask("reports")


@pytest.mark.parametrize(
    "q",
    [
        "compare product 101 and product 102",
        "compare products 101 vs 102",
        "SKU 101 versus SKU 102",
    ],
)
def test_comparison_wording(chat, q):
    answer = chat.ask(q)
    assert "SKU 101 |" in answer and "SKU 102 |" in answer


def test_explicit_breakdown_and_filters(chat):
    assert "No publishable" in chat.ask("revenue for Florida")
    assert "No publishable" in chat.ask("revenue for West Virginia")
    result = chat.ask("monthly revenue for product 101")
    assert "6 displayed month(s): USD 3,240.00" in result
    assert chat.previous.products == [101]
    chat.ask("reset")
    ranks = chat.ask("top 2 customers by total spend")
    assert "Rank 2 |" in ranks and "Rank 3 |" not in ranks


@pytest.mark.parametrize(
    "q", ["sales report for product 101", "report comparing California and Texas"]
)
def test_omitted_filter_never_queries_or_saves(chat, q):
    chat.planner = Mock(return_value=Plan(report=True))
    chat.runner.run = Mock()
    assert "could not verify" in chat.ask(q)
    chat.runner.run.assert_not_called()
    assert chat.ask("reports") == "No reports."


def test_live_verifier_reads_extra_rows(chat):
    from verify_live import displayed_values

    rows = displayed_values(chat.ask("monthly revenue"), 1)
    assert len(rows) == 6 and rows["2025-04"] == 1092
    assert displayed_values("Service unavailable", 1) == {}
