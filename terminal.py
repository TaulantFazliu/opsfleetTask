"""Present the same verified answer in interactive and redirected sessions."""

from rich import box
from rich.console import Console
from rich.table import Table


def present(console: Console, answer: str):
    if not console.is_terminal:
        print(answer)
        return
    lines = iter(answer.splitlines())
    for line in lines:
        if not line.startswith("Segment | "):
            console.print(
                line,
                markup=False,
                highlight=False,
                style="bold cyan"
                if line.startswith(("Saved report", "Next-period", "Revenue across"))
                else None,
            )
            continue
        headers = line.split(" | ")
        table = Table(box=box.SIMPLE_HEAVY, header_style="bold cyan", padding=(0, 1))
        for i, column in enumerate(headers):
            table.add_column(
                {"per_buyer": "$/buyer", "aov": "$/order"}.get(column, column.title()),
                justify="right" if i else "left",
            )
        for row in lines:
            cells = row.split(" | ")
            if len(cells) != len(headers):
                console.print(table)
                console.print(row, markup=False, highlight=False)
                break
            table.add_row(*cells)
        else:
            console.print(table)
