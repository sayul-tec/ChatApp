"""Watch for new registrations and report them.

Starts from the current set of accounts, then checks the database until a new
account shows up (or 24 hours pass). Prints the new username(s) and exits.
"""
import sqlite3
import sys
import time
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent / "chat.db"
POLL_SECONDS = 5
TIMEOUT_SECONDS = 24 * 60 * 60


def accounts():
    con = sqlite3.connect(DB_PATH)
    try:
        rows = con.execute("SELECT username, created_at FROM users").fetchall()
    finally:
        con.close()
    return {r[0]: r[1] for r in rows}


def main():
    known = accounts()
    print(f"watching {DB_PATH} ... {len(known)} accounts currently", flush=True)
    waited = 0
    while waited < TIMEOUT_SECONDS:
        time.sleep(POLL_SECONDS)
        waited += POLL_SECONDS
        try:
            current = accounts()
        except sqlite3.OperationalError:
            continue  # database busy for a moment; try again next tick
        new_names = sorted(set(current) - set(known))
        if new_names:
            for name in new_names:
                print(f"NEW REGISTRATION: {name}  (signed up {current[name]} UTC)", flush=True)
            sys.exit(0)
    print("TIMEOUT: no new registrations in 24h", flush=True)


if __name__ == "__main__":
    main()
