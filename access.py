"""Resolve live grants from the OS process identity and an operator-owned policy."""

import csv
import json
import os
import subprocess
from pathlib import Path

PROFILES = {
    "denim": ("Jeans",),
    "knitwear": ("Sweaters",),
    "executive": ("Jeans", "Sweaters"),
}
POLICY = Path(__file__).with_name("grants.json")


def principal():
    if os.name == "nt":
        import ctypes

        directory = ctypes.create_unicode_buffer(32768)
        if not ctypes.windll.kernel32.GetSystemDirectoryW(directory, len(directory)):
            raise ctypes.WinError()
        row = subprocess.check_output(
            [str(Path(directory.value) / "whoami.exe"), "/user", "/fo", "csv", "/nh"]
        )
        return next(csv.reader(row.decode(errors="replace").splitlines()))[1]
    return f"uid:{os.geteuid()}"


def live_scope(path=POLICY):
    owner = principal()
    if not path.exists():
        raise SystemExit("Missing grants.json. See README for operator setup.")
    profile = json.loads(path.read_text(encoding="utf-8-sig")).get(owner)
    if profile not in PROFILES:
        raise SystemExit("No authorized retail profile for this OS account.")
    return owner, PROFILES[profile]


if __name__ == "__main__":
    print(principal())
