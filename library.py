"""An immutable report snapshot belongs to one principal and entitlement set."""

import re
import secrets
import sqlite3
import time
from dataclasses import dataclass


@dataclass(frozen=True)
class Pending:
    ids: tuple
    token: str
    expires: float


class Library:
    def __init__(self, path, owner, categories):
        self.db = sqlite3.connect(path, timeout=2)
        self.scope = (owner, "|".join(sorted(categories)))
        self.session = secrets.token_hex(12)
        self.pending = None
        self.db.execute("""CREATE TABLE IF NOT EXISTS reports(
            id INTEGER PRIMARY KEY AUTOINCREMENT, owner TEXT, scope TEXT, session TEXT,
            body TEXT NOT NULL)""")

    def save(self, body):
        with self.db:
            return self.db.execute(
                "INSERT INTO reports(owner,scope,session,body) VALUES(?,?,?,?)",
                (*self.scope, self.session, body),
            ).lastrowid

    def command(self, text):
        pending, self.pending = self.pending, None
        if text == "cancel":
            return "Cancelled. No changes."
        if text.startswith("confirm"):
            if (
                not pending
                or time.monotonic() >= pending.expires
                or not secrets.compare_digest(
                    text.encode(), ("confirm " + pending.token).encode()
                )
            ):
                return "No valid confirmation. Start a new deletion."
            with self.db:
                self.db.execute("BEGIN IMMEDIATE")
                for rid in pending.ids:
                    count = self.db.execute(
                        "DELETE FROM reports WHERE owner=? AND scope=? AND id=?",
                        (*self.scope, rid),
                    ).rowcount
                    if count != 1:
                        self.db.rollback()
                        return "Selection changed. Nothing deleted."
            return f"Deleted {len(pending.ids)} report(s)."
        query = "SELECT id,body FROM reports WHERE owner=? AND scope=?"
        if text in ("reports", "list reports"):
            rows = self.db.execute(query + " ORDER BY id DESC LIMIT 50", self.scope)
            return (
                "\n".join(f"#{i} {body.splitlines()[0]}" for i, body in rows)
                or "No reports."
            )
        if match := re.fullmatch(r"show report #?(\d{1,12})", text):
            row = self.db.execute(
                query + " AND id=?", (*self.scope, int(match[1]))
            ).fetchone()
            return row[1] if row else "No accessible report."
        if not re.match(r"(delete|remove)\b", text):
            return None
        match = re.fullmatch(
            r"(?:delete|remove) (?:all )?(?:the )?reports (?:we made )?"
            r"(?:(?:in|from) this conversation|mentioning ([a-z0-9 -]{2,48}))",
            text,
        )
        if not match:
            return (
                "Specify reports in this conversation or reports mentioning a phrase."
            )
        term = match[1]
        clause = " AND instr(lower(body),?)>0" if term else " AND session=?"
        rows = self.db.execute(
            query + clause + " ORDER BY id LIMIT 101",
            (*self.scope, term or self.session),
        ).fetchall()
        if not rows:
            return "No matching reports."
        if len(rows) > 100:
            return "Over 100 matches. Narrow your selection."
        self.pending = Pending(
            tuple(i for i, _ in rows), secrets.token_hex(4), time.monotonic() + 60
        )
        preview = "\n".join(f"#{i} {body.splitlines()[0]}" for i, body in rows)
        return (
            f"Permanently delete {len(rows)} report(s)?\n{preview}\n"
            f"Type confirm {self.pending.token} within 60 seconds or cancel. Any other turn cancels."
        )
