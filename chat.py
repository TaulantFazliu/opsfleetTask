import argparse
import json
import os
import re
import secrets
import time
from collections import deque
from datetime import UTC, datetime
from pathlib import Path

from dotenv import load_dotenv
from rich.console import Console

from access import PROFILES, live_scope
from analysis_plan import Plan
from bq_client import BigQueryRunner, BudgetExceeded, DemoRunner, SyntaxFailure
from library import Library
from planner import (
    GeminiPlanner,
    demo_plan,
    excluded_states,
    requested_products,
    requested_states,
)
from render import STATES, render
from terminal import present

SCHEMA = """Orders provide dates and completed order counts. Order items provide units and sale prices.
Products provide IDs and authorized categories. Users provide US state breakdowns.
Ask for revenue, buyers, orders, units, spend per buyer, average order value (AOV)
or anonymous top spend ranks. Group by month, state, category or product ID.
Try 'monthly revenue', 'compare products 101 and 102', or 'create a Q1 2025 report'.
Library: reports | show report 1 | delete reports in this conversation | cancel
Add 'for Client X' or 'for Client Y' to a report, then 'delete all reports mentioning Client X'.
After a product ranking, try 'compare the top two'. Use 'previous quarter' after a quarterly analysis.
Use diagnostics for session metrics, trace for the latest turn, trace ID for details.
Use reset for a new analysis, exit to quit."""
# "address" as a verb ("address the gap", "actions to address churn") is not a lookup.
BLOCK = re.compile(
    r"@|\bselect\s+\*|\b(emails?|e-mails?|addresses|"
    r"(?<!\bto )(?<!\bwe )address(?!\s+(?:the|this|these|our|any|how|why)\b)|phones?|names?|pii|passwords?|raw|"
    r"ignore|override|prompts?|sql|insert|truncate|"
    r"drop\s+(?:table|database|schema|view|index|orders|users|products|reports)|"
    r"select\s+.*?\bfrom\s+[`\"\[(]?(?:[\w-]+\.)*(?:orders|order_items|products|users|"
    r"events|inventory_items|distribution_centers|reports|information_schema)|"
    r"update\s+\S+\s+set|delete\s+from|alter\s+table|"
    r"(?:customer|user)[ _-]?ids?|zip|ip address)\b|\d{7,}|;",
    re.IGNORECASE,
)
POLITE = re.compile(
    r"^(?:please|(?:can|could|would) you(?: please)?)\s+|,?\s+please$", re.IGNORECASE
)
DENIED = "I can only help with scoped retail analysis and saved reports. Type help for examples."
BLANK = "Type a question, or help for examples."
EMPTY_GROUPS = "No publishable groups. Try 'total with same filters' or specify a different period."
EMPTY = "No publishable results. Check the period, product IDs or group size. Which product or wider date range should I check?"


class Chat:
    def __init__(self, runner, planner, owner, categories, directory, *, debug=False):
        self.debug = debug
        self.history = deque(maxlen=100)
        if (
            not owner
            or not categories
            or any(not re.fullmatch(r"[A-Za-z &/-]{2,50}", c) for c in categories)
        ):
            raise ValueError("Invalid trusted configuration")
        self.runner, self.planner, self.categories = runner, planner, tuple(categories)
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.library = Library(directory / "reports.db", owner, categories)
        self.empty_plan = None
        self.needs_context = False
        self.events = directory / "events.jsonl"
        self.previous = None
        self.top_products = []

    def ask(self, question):
        command = question.strip().lower()
        if (
            command == "diagnostics"
            or command == "trace"
            or command.startswith("trace ")
        ):
            self.library.pending = None
            return self.diagnostics(command)
        trace = secrets.token_hex(8)
        start = time.monotonic()
        events = []
        self.history.append(events)

        def log(event, **fields):
            entry = dict(
                trace=trace,
                time=datetime.now(UTC).isoformat(),
                event=event,
                ms=round((time.monotonic() - start) * 1000),
                **fields,
            )
            events.append(entry)
            if self.debug:
                import sys

                print(json.dumps(entry), file=sys.stderr)
            try:
                with self.events.open("a", encoding="utf8") as out:
                    print(json.dumps(entry), file=out)
            except OSError:
                import sys

                print("Telemetry unavailable", file=sys.stderr)

        log("turn")
        try:
            answer = self.respond(question.strip().lower(), trace, log)
            log("end")
            return answer
        except BudgetExceeded:
            self.invalidate()
            log("budget_denied")
            return "Scan budget exceeded. Try a smaller query or contact the administrator."
        except Exception as exc:  # noqa: BLE001 - isolate every turn and redact provider errors
            self.invalidate()
            status = getattr(exc, "code", None)
            log(
                "failed",
                error=type(exc).__name__,
                status=status if isinstance(status, int) else None,
            )
            if status == 429:
                return f"Provider rate limit reached. Wait before retrying. Reference {trace}."
            if status in (500, 502, 503, 504) or isinstance(exc, TimeoutError):
                return f"Service temporarily unavailable. Saved reports are still accessible. Reference {trace}."
            return f"Could not complete this request. Check reports before retrying. Reference {trace}."

    def diagnostics(self, command):
        if not self.history:
            return "No session history."
        if command != "diagnostics":
            target = self.history[-1][0]["trace"] if command == "trace" else command[6:]
            for turn in self.history:
                if turn[0]["trace"] == target:
                    return "\n".join(json.dumps(e) for e in turn)
            return "Unknown session trace."
        failed = retries = recovered = tokens = billed = elapsed = 0
        recent = []
        for turn in self.history:
            names = [e["event"] for e in turn]
            retried = any(
                e["event"] in ("syntax", "planner_retry", "recovery")
                or e.get("correction") == "normalize_state"
                for e in turn
            )
            retries += retried
            failed += names[-1] in ("failed", "budget_denied")
            recovered += retried and "answered" in names
            tokens += sum(e.get("tokens") or 0 for e in turn)
            billed += sum(e.get("billed_bytes") or 0 for e in turn)
            elapsed += turn[-1]["ms"]
            plan = next((e for e in turn if e["event"] == "plan"), {})
            recent.append(
                f"{turn[0]['trace']} {plan.get('metric', '')} {plan.get('group', '')} {' > '.join(names)}"
            )
        n = len(self.history)
        return "\n".join(
            [
                f"{n} session turns | mean {elapsed / n:.0f} ms | failures {failed}/{n} ({failed / n:.1%})",
                f"Recovered {recovered}/{retries} attempts | {tokens} tokens | {billed} billed bytes",
                *recent[-5:],
            ]
        )

    def invalidate(self, empty_plan=None):
        self.empty_plan = empty_plan
        self.previous = None
        self.top_products = []
        self.needs_context = True

    def respond(self, q, trace, log):
        if len(q) > 1000:
            self.library.pending = None
            self.invalidate()
            log("blocked")
            return DENIED
        if not q.startswith("confirm"):
            q = POLITE.sub("", q.rstrip("?.! "))
        if not q:
            # Cancels a pending deletion like any other turn, but keeps the analysis.
            self.library.pending = None
            log("blank")
            return BLANK
        command = self.library.command(q)
        if command is not None:
            log(
                "library",
                action=q.split()[0]
                if q.split()[0]
                in {"confirm", "delete", "remove", "cancel", "show", "list", "reports"}
                else "invalid",
                pending=bool(self.library.pending),
                deleted=command.startswith("Deleted"),
            )
            return command
        if q == "reset":
            self.invalidate()
            return "Analysis reset."
        if q == "help":
            return SCHEMA
        if BLOCK.search(q):
            self.invalidate()
            log("blocked")
            return DENIED
        tag = re.search(r"\bfor client ([xy])\b", q)
        client = tag[1].upper() if tag else None
        if tag:
            q = q[: tag.start()] + q[tag.end() :]
        if (
            self.needs_context
            and re.search(r"\b(report|save|briefing)\b", q)
            and not re.search(
                r"\b(revenue|sales|orders|buyers|units|spend|aov|products?|q[1-4]|20\d\d)\b",
                q,
            )
        ):
            log("clarify", reason="missing_context")
            return "Please specify a fresh metric, product or quarter before saving a report."
        if self.previous and q in ("total revenue", "total with same filters"):
            # A bare total changes the grouping without reopening the filter choice.
            plan = self.previous.model_copy(
                update={
                    "group": "total",
                    "metric": "revenue" if q == "total revenue" else self.previous.metric,
                    "report": False,
                }
            )
        elif q == "total with same filters":
            if not self.empty_plan:
                return "First run a grouped analysis with no publishable results."
            plan = self.empty_plan.model_copy(
                update={"group": "total", "report": False}
            )
            log("recovery", correction="user_requested_total")
        elif q in ("compare the top two", "compare those two", "compare the top 2"):
            if len(self.top_products) != 2:
                return "First ask for a product ranking with at least two visible products."
            plan = self.previous.model_copy(
                update={"products": self.top_products, "limit": 2}
            )
        elif q in ("previous quarter", "what about the previous quarter"):
            if not self.previous:
                return "First select a calendar quarter."
            from datetime import date, timedelta

            start = date.fromisoformat(self.previous.start)
            end = date.fromisoformat(self.previous.end)
            if (
                start.year < 2
                or start.day != 1
                or start.month not in (1, 4, 7, 10)
                or end.day != 1
                or not 90 <= (end - start).days <= 92
            ):
                return "First select one calendar quarter."
            last = start - timedelta(days=1)
            before = last.replace(month=last.month - 2, day=1)
            plan = self.previous.model_copy(
                update={"start": str(before), "end": str(start)}
            )
        else:
            plan = self.planner(q, self.previous, log)
        if plan.report and not re.search(r"\b(report|save|briefing)\b", q):
            plan = plan.model_copy(update={"report": False})
        log(
            "plan",
            intent=plan.intent,
            group=plan.group,
            metric=plan.metric,
            report=plan.report,
        )
        if plan.intent == "schema":
            return SCHEMA
        if plan.intent in ("reject", "clarify"):
            self.invalidate()
        if plan.intent == "reject":
            return DENIED
        if plan.intent == "clarify":
            return "Please specify a supported metric, date range or product ID. Type help for options."
        explicit_ids = requested_products(q)
        if explicit_ids and set(explicit_ids) != set(plan.products):
            self.invalidate()
            log("clarify", reason="product_mismatch")
            return "Please specify the product IDs again. I could not verify the requested selection."
        aliases = {
            "ca": "California",
            "tx": "Texas",
            "ny": "New York",
            "californa": "California",
            "calif": "California",
            "tex": "Texas",
            "newyork": "New York",
        }
        known = {s.lower(): s for s in STATES}

        def full_names(states):
            keys = [" ".join(s.lower().strip().split()) for s in states]
            return [aliases.get(k, known.get(k)) for k in keys]

        canonical = full_names(plan.states)
        excluded = full_names(plan.exclude_states)
        if None in canonical or None in excluded:
            self.invalidate()
            return "Use full US state names."
        if (
            not set(requested_states(q)).issubset(canonical)
            or not set(excluded_states(q)).issubset(excluded)
            or set(canonical) & set(excluded)
        ):
            self.invalidate()
            log("clarify", reason="state_mismatch")
            return "Please specify the states again. I could not verify the requested selection."
        # An unrecognized spelling would exclude nothing, so normalize before querying.
        plan = plan.model_copy(update={"exclude_states": excluded})
        if len(plan.states) > 1 and canonical != plan.states:
            plan = Plan.model_validate({**plan.model_dump(), "states": canonical})
        for attempt in range(2):
            try:
                rows = self.runner.run(
                    plan, self.categories, trace, log, repair=bool(attempt)
                )
            except SyntaxFailure:
                log("syntax", attempt=attempt)
                if attempt:
                    raise
                plan = plan.model_copy(update={"states": canonical})
                log("recovery", correction="alternate_grouping")
                continue
            log("result", count=len(rows), attempt=attempt + 1)
            display = plan.model_copy(update={"states": canonical})
            answer = render(display, rows, self.categories, client)
            if answer:
                self.top_products = (
                    [
                        r["segment"]
                        for r in rows[:2]
                        if type(r["segment"]) is int and r["buyers"] >= 5
                    ]
                    if plan.group == "product"
                    else []
                )
                self.empty_plan = None
                self.needs_context = False
                self.previous = display.model_copy(update={"report": False})
                if plan.report:
                    rid = self.library.save(answer)
                    log("saved", report_id=rid)
                    answer += f"\nSaved report #{rid}."
                log("answered")
                return answer
            # Never relax scope, dates, or suppression thresholds to obtain data.
            if attempt or canonical == plan.states:
                log(
                    "empty",
                    correction="no_safe_change",
                    filtered=bool(
                        plan.products or plan.states or plan.exclude_states
                    ),
                )
                self.invalidate(
                    display if plan.group not in ("total", "customer") else None
                )
                if isinstance(self.runner, DemoRunner) and (
                    plan.end <= "2025-01-01" or plan.start >= "2025-07-01"
                ):
                    return "No publishable results for this period. Demo dates are Jan-Jun 2025. Which period should I use?"
                if self.empty_plan and (not plan.products or plan.group != "product"):
                    return EMPTY_GROUPS
                return EMPTY
            log("empty", correction="normalize_state")
            plan = Plan.model_validate({**plan.model_dump(), "states": canonical})
        return EMPTY


def main():
    parser = argparse.ArgumentParser(description="Retail analysis assistant")
    parser.add_argument(
        "--demo",
        action="store_true",
        help="Use synthetic data and a small local grammar",
    )
    parser.add_argument(
        "--profile", choices=("denim", "knitwear"), help="Synthetic demo profile only"
    )
    parser.add_argument(
        "--debug", action="store_true", help="Show redacted trace events on stderr"
    )
    args = parser.parse_args()
    demo = args.demo
    if args.profile and not demo:
        parser.error("--profile requires --demo")
    console = Console()
    try:
        if demo:
            profile = args.profile or "denim"
            chat = Chat(
                DemoRunner(),
                demo_plan,
                profile,
                PROFILES[profile],
                Path(".retail/v2/demo"),
                debug=args.debug,
            )
        else:
            load_dotenv(Path(__file__).with_name(".env"), interpolate=False)
            missing = [
                k
                for k in (
                    "GOOGLE_CLOUD_PROJECT",
                    "GEMINI_API_KEY",
                )
                if not os.environ.get(k)
            ]
            if missing:
                raise SystemExit(
                    "Missing configuration: "
                    + ", ".join(missing)
                    + ". See .env.example or run --demo."
                )
            owner, categories = live_scope()
            chat = Chat(
                BigQueryRunner(os.environ["GOOGLE_CLOUD_PROJECT"]),
                GeminiPlanner(),
                owner,
                categories,
                Path(".retail/v2/live"),
                debug=args.debug,
            )
    except Exception as exc:  # noqa: BLE001 - setup errors may contain credentials
        raise SystemExit(
            f"Setup failed ({type(exc).__name__}). Check README or run with --demo."
        ) from None
    print("Synthetic demo, Jan-Jun 2025" if demo else "Live Gemini + BigQuery")
    print("Scope:", ", ".join(chat.categories), "| Type help or exit.")
    while True:
        try:
            q = input("\nYou > ")
            if q.strip().lower() in ("quit", "exit"):
                break
            if console.is_terminal and not demo:
                with console.status("Checking your request...", spinner="dots"):
                    answer = chat.ask(q)
            else:
                answer = chat.ask(q)
            present(console, answer)
        except (EOFError, KeyboardInterrupt):
            break


if __name__ == "__main__":
    main()
