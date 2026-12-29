import subprocess
import sys
from io import StringIO
from pathlib import Path

from rich.console import Console

from bq_client import DemoRunner
from chat import Chat
from planner import demo_plan
from terminal import present


def test_navigation(tmp_path):
    chat = Chat(DemoRunner(), demo_plan, "demo", ["Jeans"], tmp_path)
    assert "First ask" in chat.ask("compare the top two")
    chat.ask("revenue by product")
    assert "Revenue gap" in chat.ask("compare the top two")
    chat.ask("reset")
    assert "First ask" in chat.ask("compare the top two")
    report = chat.ask("create a Q2 2025 report")
    assert "Q3 2025" in report and "3,420.00" in report
    assert "2,988.00" in chat.ask("previous quarter")
    assert "#2" not in chat.ask("reports")
    out = StringIO()
    present(
        Console(file=out, width=120, force_terminal=True, color_system=None), report
    )
    assert "$/buyer" in out.getvalue() and "Saved report" in out.getvalue()


def test_cli_walkthrough(tmp_path):
    script = Path(__file__).with_name("chat.py").resolve()
    commands = [
        "what data is available?",
        "compare total revenue for products 101 and 102",
        "reset",
        "create a Q1 2025 report for Client X",
        "delete all reports mentioning Client X",
        "cancel",
        "show report 1",
        "diagnostics",
        "exit",
    ]
    run = subprocess.run(
        [sys.executable, str(script), "--demo"],
        cwd=tmp_path,
        input="\n".join(commands) + "\n",
        text=True,
        capture_output=True,
        timeout=30,
        check=True,
    )
    assert "Orders provide" in run.stdout and "Revenue gap" in run.stdout
    assert "Permanently delete 1 report" in run.stdout
    assert run.stdout.count("USD 2,988.00") == 2
    assert "failures 0/" in run.stdout
    assert not run.stderr
