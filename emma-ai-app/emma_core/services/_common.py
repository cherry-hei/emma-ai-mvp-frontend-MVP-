"""Period / time helpers shared by the Phase 3 services.

Phase 1 services grew their own private copies of these; new code shares one
implementation so "which roster version am I looking at?" answers the same way
on every screen.
"""
from __future__ import annotations

import calendar
from datetime import date as Date, datetime, timezone
from zoneinfo import ZoneInfo

from ..errors import RosterReadConflict
from ..shifttime import day_spans, paid_minutes, to_minutes

LEAVE_CODES = {"AL", "SL", "DSL"}        # non-working codes that mean "away"
OFF_CODES = {"OFF", "DO", "SLEEP"}       # non-working codes that mean "free"


HK_TZ = ZoneInfo("Asia/Hong_Kong")


def hk_today() -> Date:
    """Today's calendar date in Hong Kong.

    ``hk_today()`` follows the server timezone (UTC in deployment), so
    between 00:00 and 08:00 Hong Kong time it still reports yesterday.
    All user-facing "today" values must go through here.
    """
    return datetime.now(HK_TZ).date()


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def iso(v) -> str:
    """Date-ish value -> 'YYYY-MM-DD'."""
    return str(v)[:10]


def as_date(v) -> Date:
    return v if isinstance(v, Date) else Date.fromisoformat(iso(v))


to_min = to_minutes


def shift_minutes(shift: dict) -> int:
    """Paid minutes for a shift row - segment-aware, so a split A/N shift counts
    its two duty windows, not the elapsed span between them."""
    return paid_minutes(shift)


def day_intervals(start: int, end: int) -> list[tuple[int, int]]:
    """Split a possibly cross-midnight window into same-day [start, end) intervals."""
    return day_spans(start, end, end <= start)


def overlaps(a_start: int | None, a_end: int | None, b_start: int, b_end: int) -> bool:
    if a_start is None or a_end is None:
        return False
    for x0, x1 in day_intervals(a_start, a_end):
        for y0, y1 in day_intervals(b_start, b_end):
            if x0 < y1 and y0 < x1:
                return True
    return False


def month_bounds(on: Date | None = None) -> tuple[str, str]:
    on = on or hk_today()
    last = calendar.monthrange(on.year, on.month)[1]
    return f"{on.year:04d}-{on.month:02d}-01", f"{on.year:04d}-{on.month:02d}-{last:02d}"


# ── roster period / version resolution ───────────────────────────────────────
def current_period(client, facility_id: str) -> dict | None:
    """The rostered period covering today, else the most recent rostered one.

    Every caller pairs this with ``operative_version`` and reports on the roster it
    finds, so a period that only exists to carry leave entitlements - open for
    planning, no shifts on it yet - is not the operative period. Preferring a
    rostered one keeps the dashboards and KPIs on the last real roster instead of
    blanking out the moment a future cycle is opened.
    """
    # SQL: select * from roster_periods
    #      where facility_id = :facility_id
    #      order by period_start desc
    # (the "covers today" and "has a roster" tests are done in Python below)
    rows = (client.table("roster_periods").select("*")
            .eq("facility_id", facility_id)
            .order("period_start", desc=True).execute().data)
    if not rows:
        return None
    # SQL: select period_id, version_type, status from roster_versions
    #      where facility_id = :facility_id
    versions = (client.table("roster_versions")
                .select("period_id,version_type,status")
                .eq("facility_id", facility_id).execute().data)
    rostered = {
        v["period_id"] for v in versions
        if v.get("status") == "published" or v.get("version_type") == "manual"
    }
    today = hk_today().isoformat()
    covers_today = [
        p for p in rows                              # newest first
        if iso(p["period_start"]) <= today <= iso(p["period_end"])
    ]
    for group in (covers_today, rows):
        for p in group:
            if p["id"] in rostered:
                return p
    return covers_today[0] if covers_today else rows[0]


def resolve_period(client, facility_id: str, period_id: str | None) -> dict | None:
    if not period_id:
        return current_period(client, facility_id)
    # SQL: select * from roster_periods
    #      where facility_id = :facility_id and id = :period_id
    rows = (client.table("roster_periods").select("*")
            .eq("facility_id", facility_id).eq("id", period_id).execute().data)
    return rows[0] if rows else None


def operative_version(client, facility_id: str, period_id: str) -> dict | None:
    """The version that represents reality for a period: the published one if there
    is one, else the manual draft. Never an A/B/C candidate - those are proposals."""
    # SQL: select * from roster_versions
    #      where facility_id = :facility_id and period_id = :period_id
    #      order by created_at desc
    # (published-then-manual preference is applied in Python, not in the query)
    rows = (client.table("roster_versions").select("*")
            .eq("facility_id", facility_id).eq("period_id", period_id)
            .order("created_at", desc=True).execute().data)
    published = [v for v in rows if v.get("status") == "published"]
    if published:
        return published[0]
    manual = [v for v in rows if v.get("version_type") == "manual"
              and v.get("status", "draft") == "draft"]
    return manual[0] if manual else None


# PostgREST puts every filter in the query string, so `in_` with a long id list
# can exceed the server's request-line limit and come back as a bare 400. One real
# 28-day cycle for 48 staff is ~1,100 shifts, which is already past it. Every read
# that fans out over a roster's ids goes through the helpers below so the request
# is split rather than rejected.
IN_CHUNK = 120


def _revision(client, facility_id, version_id):
    rows = (client.table("roster_versions").select("id,content_updated_at,status")
            .eq("facility_id", facility_id).eq("id", version_id).execute().data)
    return rows[0] if rows else None


def check_revision(client, facility_id, version):
    current = _revision(client, facility_id, version["id"])
    if not current or any(current.get(k) != version.get(k) for k in ("content_updated_at", "status")):
        raise RosterReadConflict("Roster changed during read. Please reload.")


def version_rows(client, facility_id: str, version_id: str, *, table="shifts",
                 select="*", start=None, end=None, working_only=False, version=None) -> list[dict]:
    """Read a complete version or reject a concurrent edit across pages."""
    before = dict(version or _revision(client, facility_id, version_id) or {})

    def read_pages():
        rows = []
        total = None
        while True:
            query = (client.table(table).select(select, count="exact")
                     .eq("facility_id", facility_id).eq("roster_version_id", version_id))
            if start is not None:
                query = query.gte("date", str(start))
            if end is not None:
                query = query.lte("date", str(end))
            if working_only:
                query = query.eq("is_working", True)
            if rows:
                query = query.gt("id", rows[-1]["id"])
            page = query.order("id").limit(500).execute()
            if total is None:
                total = page.count
            if page.count is None or len(rows) + page.count != total:
                raise RosterReadConflict("Roster size changed during read. Please reload.")
            if len(page.data) > page.count or (not page.data and len(rows) < total):
                raise RosterReadConflict("Incomplete roster response. Please reload.")
            multiple = bool(rows)
            rows.extend(page.data)
            if len(rows) == total:
                return rows, multiple

    rows, multiple = read_pages()
    if multiple:
        if not before or not before.get("content_updated_at"):
            raise RosterReadConflict("Cannot verify the roster revision. Please reload.")
        # Task completion does not advance the shift content timestamp.
        if table == "task_assignments" and rows != read_pages()[0]:
            raise RosterReadConflict("Tasks changed during read. Please reload.")
        check_revision(client, facility_id, before)
    return rows


def operative_shifts(client, facility_id, start, end, *, published_only=False):
    """Prefer published rosters and reject ambiguous dates within the same priority."""
    periods = (client.table("roster_periods").select("id,period_start,period_end")
               .eq("facility_id", facility_id)
               .lte("period_start", str(end)).gte("period_end", str(start))
               .execute().data)
    by_day = {}
    for period in periods:
        version = operative_version(client, facility_id, period["id"])
        if not version:
            continue
        published = version.get("status") == "published"
        if published_only and not published:
            continue
        first = max(start, as_date(period["period_start"]))
        last = min(end, as_date(period["period_end"]))
        rows = version_rows(client, facility_id, version["id"], start=first, end=last,
                            version=version)
        for row in rows:
            day = iso(row["date"])
            sources = by_day.setdefault(day, {})
            sources.setdefault((published, version["id"]), []).append(row)
    shifts = []
    for day, sources in sorted(by_day.items()):
        published = [rows for (live, _), rows in sources.items() if live]
        candidates = published or list(sources.values())
        if len(candidates) != 1:
            raise RosterReadConflict(f"Overlapping roster periods on {day}. Confirm the active cycle.")
        shifts.extend(candidates[0])
    return shifts


def fetch_in(client, table: str, column: str, values, *, select: str = "*",
             filters: dict | None = None) -> list[dict]:
    """`select <select> from <table> where <column> = any(:values)`, chunked."""
    values = list(values)
    rows: list[dict] = []
    for start in range(0, len(values), IN_CHUNK):
        query = client.table(table).select(select)
        for key, value in (filters or {}).items():
            query = query.eq(key, value)
        rows.extend(query.in_(column, values[start:start + IN_CHUNK]).execute().data)
    return rows


def assignments_for_shifts(client, shift_ids, *, select: str = "*",
                           facility_id: str | None = None,
                           staff_id: str | None = None) -> list[dict]:
    """Assignments for a roster's shifts - the codebase's most common fan-out.

    # SQL: select <select> from shift_assignments
    #      where shift_id = any(:shift_ids)
    #        [and facility_id = :facility_id] [and staff_id = :staff_id]
    """
    filters = {key: value for key, value in
               (("facility_id", facility_id), ("staff_id", staff_id)) if value}
    return fetch_in(client, "shift_assignments", "shift_id", shift_ids,
                    select=select, filters=filters)


def staff_by_id(client, facility_id: str) -> dict[str, dict]:
    # SQL: select s.*, jsonb_build_object('name', u.name) as unit
    #      from staff s
    #      left join facility_units u on u.id = s.primary_unit_id
    #      where s.facility_id = :facility_id
    rows = (client.table("staff").select("*, unit:facility_units(name)")
            .eq("facility_id", facility_id).execute().data)
    return {r["id"]: r for r in rows}


def staff_brief(st: dict | None) -> dict:
    """The staff fields every Phase 3 list row shows."""
    if not st:
        return {"staff_id": None, "name": "-", "name_en": None, "rank": None, "unit_name": None}
    unit = st.get("unit") or {}
    return {
        "staff_id": st["id"], "name": st.get("name") or "-",
        "name_en": st.get("name_en"), "rank": st.get("rank"),
        "unit_name": unit.get("name"),
    }
