"""Rename Care Home A to 「救世軍」 in the database.

The old label appended a suffix to 救世軍; the correct name is simply 救世軍.
Seed/code already use the new name - this script updates existing rows:
the facility (code A) and its organisation (code ORG_A).

Dry-run by default; pass --apply to write. Uses the service-role client,
so run it only against the intended project with reviewed credentials.

    python scripts/rename_salvation_army.py            # show what would change
    python scripts/rename_salvation_army.py --apply    # update rows
"""
from __future__ import annotations

import argparse
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

NEW_NAME = "救世軍"
TARGETS = (("facilities", "code", "A"), ("organisations", "code", "ORG_A"))


def plan_renames(rows_by_table: dict[str, list[dict]]) -> list[tuple[str, str, str]]:
    """Pure: (table, id, old_name) for every row not already named 救世軍."""
    plan = []
    for table, rows in rows_by_table.items():
        for row in rows:
            if row.get("name") != NEW_NAME:
                plan.append((table, row["id"], row.get("name") or ""))
    return plan


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true",
                        help="actually update rows (default: dry-run)")
    args = parser.parse_args()

    from emma_core.db import get_service_client

    sb = get_service_client()
    rows_by_table = {}
    for table, column, code in TARGETS:
        rows_by_table[table] = (
            sb.table(table).select("id,code,name").eq(column, code).execute().data
        )
        if not rows_by_table[table]:
            print(f"{table}: no row with {column}={code} (nothing to rename)")
    plan = plan_renames(rows_by_table)
    if not plan:
        print(f"Already named {NEW_NAME}; nothing to do.")
        return 0
    for table, row_id, old_name in plan:
        print(f"{table} {row_id}: {old_name!r} -> {NEW_NAME!r}")
        if args.apply:
            sb.table(table).update({"name": NEW_NAME}).eq("id", row_id).execute()
    print("Applied." if args.apply else "Dry-run only; re-run with --apply to write.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
