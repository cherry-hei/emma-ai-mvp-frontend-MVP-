"""Seed synthetic staff + demand into an EMPTY facility, for AI-roster trials.

AI rostering derives demand from the source manual roster's working shifts;
an empty facility (no active staff and/or no working shifts) can only return
a deficit report. This script bootstraps a clearly-labelled synthetic
workforce (names prefixed SYN-) plus a 28-day manual roster so A/B/C have
something real to optimise. It refuses to touch a facility that already has
active staff, and is a dry-run unless --apply is passed.

    python scripts/seed_synthetic_facility.py --facility-code A
    python scripts/seed_synthetic_facility.py --facility-code A --apply

Synthetic rows are identifiable by the SYN- name prefix and can be deleted
by filtering staff.name like 'SYN-%' (assignments cascade from staff? verify
before deleting - this script never deletes anything).
"""
from __future__ import annotations

import argparse
import pathlib
import sys
from datetime import date as Date, timedelta

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

# (rank, count) - enough cover for A/P/N demand below with rest days.
SYNTHETIC_STAFF = (("RN", 2), ("EN", 2), ("HW", 2), ("CW", 6), ("PCW", 2))
SHIFT_DEFS = (
    ("A", "Morning", "07:00", "15:00", False, True, 480),
    ("P", "Afternoon", "13:30", "21:30", False, True, 480),
    ("N", "Night", "21:30", "07:00", True, True, 570),
    ("OFF", "Day Off", None, None, False, False, None),
)
# Daily demand: (shift_type, rank, headcount)
DAILY_DEMAND = (
    ("A", "RN", 1), ("A", "EN", 1), ("A", "HW", 1), ("A", "CW", 2),
    ("P", "CW", 1), ("P", "PCW", 1), ("N", "CW", 1),
)
PERIOD_DAYS = 28


def synthetic_staff_rows(facility_id: str) -> list[dict]:
    rows = []
    for rank, count in SYNTHETIC_STAFF:
        for i in range(1, count + 1):
            rows.append({
                "facility_id": facility_id,
                "name": f"SYN-{rank}-{i}",
                "name_en": f"Synthetic {rank} {i}",
                "rank": rank,
                "employment_type": "local_ft",
                "contracted_hours": 44,
                "is_audited_for_medication": rank in ("RN", "EN", "HW"),
                "status": "active",
            })
    return rows


def demand_plan(start: Date, staff_by_rank: dict[str, list[str]]) -> list[dict]:
    """Pure demand plan: one entry per (day, shift, rank, head) with a rotating
    assignee so the source roster itself is a plausible feasible baseline
    (each person works at most 5 of every 7 days by rotation offset)."""
    plan = []
    counters: dict[str, int] = {}
    for offset in range(PERIOD_DAYS):
        day = start + timedelta(days=offset)
        for shift_type, rank, headcount in DAILY_DEMAND:
            pool = staff_by_rank.get(rank) or []
            for _ in range(headcount):
                assignee = None
                if pool:
                    idx = counters.get(rank, 0)
                    counters[rank] = idx + 1
                    # Rotate through the pool; with >=2 per rank nobody is
                    # picked on consecutive days for the same daily slot.
                    assignee = pool[idx % len(pool)]
                plan.append({
                    "date": day, "shift_type": shift_type, "rank": rank,
                    "staff_id": assignee,
                })
    return plan


def _next_monday(today: Date) -> Date:
    return today + timedelta(days=(7 - today.weekday()) % 7 or 7)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--facility-code", default="A")
    parser.add_argument("--start", default=None,
                        help="period start YYYY-MM-DD (default: next Monday)")
    parser.add_argument("--apply", action="store_true",
                        help="actually insert rows (default: dry-run)")
    args = parser.parse_args()
    start = Date.fromisoformat(args.start) if args.start else _next_monday(Date.today())

    from emma_core.db import get_service_client

    sb = get_service_client()
    facilities = (sb.table("facilities").select("id,code,name,org_id")
                  .eq("code", args.facility_code).execute().data)
    if not facilities:
        print(f"No facility with code {args.facility_code!r}; nothing seeded.")
        return 2
    facility = facilities[0]
    active = (sb.table("staff").select("id")
              .eq("facility_id", facility["id"]).eq("status", "active")
              .execute().data)
    if active:
        print(f"Facility {facility['name']} already has {len(active)} active "
              "staff; synthetic seed is only for empty facilities. No-op.")
        return 0

    staff_rows = synthetic_staff_rows(facility["id"])
    print(f"Facility {facility['name']} ({facility['code']}) is empty. "
          f"Would seed {len(staff_rows)} synthetic staff and a "
          f"{PERIOD_DAYS}-day manual roster from {start} "
          f"({sum(h for _, _, h in DAILY_DEMAND)} demand headcount/day).")
    if not args.apply:
        print("Dry-run only; re-run with --apply to write.")
        return 0

    def ins(table: str, row: dict) -> str:
        return sb.table(table).insert(row).execute().data[0]["id"]

    def ins_many(table: str, rows: list[dict]) -> list[str]:
        if not rows:
            return []
        return [r["id"] for r in sb.table(table).insert(rows).execute().data]

    # Shift definitions are org-scoped; only add the ones that are missing.
    existing_defs = set()
    if facility.get("org_id"):
        existing_defs = {
            row["shift_type"]
            for row in sb.table("shift_definitions").select("shift_type")
            .eq("org_id", facility["org_id"]).execute().data
        }
    ins_many("shift_definitions", [
        {"facility_id": facility["id"], "org_id": facility.get("org_id"),
         "shift_type": code, "label": label, "start_time": begin,
         "end_time": end, "cross_midnight": cross, "is_working": working,
         "paid_minutes": paid}
        for code, label, begin, end, cross, working, paid in SHIFT_DEFS
        if code not in existing_defs
    ])

    staff_ids = ins_many("staff", staff_rows)
    ins_many("staff_contracts", [
        {"facility_id": facility["id"], "staff_id": sid, "weekly_hours": 44,
         "max_weekly_hours": 54, "min_rest_minutes": 660,
         "allowed_shift_types": ["A", "P", "N"],
         "effective_from": str(start)}
        for sid in staff_ids
    ])
    staff_by_rank: dict[str, list[str]] = {}
    for row, sid in zip(staff_rows, staff_ids):
        staff_by_rank.setdefault(row["rank"], []).append(sid)

    period_id = ins("roster_periods", {
        "facility_id": facility["id"], "period_start": str(start),
        "period_end": str(start + timedelta(days=PERIOD_DAYS - 1)),
        "cycle_type": "28day", "status": "planning",
    })
    version_id = ins("roster_versions", {
        "facility_id": facility["id"], "period_id": period_id,
        "version_type": "manual", "label": "Synthetic seed roster",
        "status": "draft",
    })
    defs = {code: (begin, end, cross, paid)
            for code, _, begin, end, cross, _, paid in SHIFT_DEFS}
    plan = demand_plan(start, staff_by_rank)
    shift_ids = ins_many("shifts", [
        {"facility_id": facility["id"], "roster_version_id": version_id,
         "date": str(item["date"]), "shift_type": item["shift_type"],
         "start_time": defs[item["shift_type"]][0],
         "end_time": defs[item["shift_type"]][1],
         "cross_midnight": defs[item["shift_type"]][2],
         "required_rank": item["rank"], "required_count": 1,
         "is_working": True, "paid_minutes": defs[item["shift_type"]][3]}
        for item in plan
    ])
    ins_many("shift_assignments", [
        {"facility_id": facility["id"], "shift_id": shift_id,
         "staff_id": item["staff_id"], "role": item["rank"],
         "status": "assigned", "is_agency": False, "tasks": []}
        for shift_id, item in zip(shift_ids, plan) if item["staff_id"]
    ])
    print(f"Seeded {len(staff_ids)} staff, period {period_id}, "
          f"manual version {version_id}, {len(plan)} demand shifts.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
