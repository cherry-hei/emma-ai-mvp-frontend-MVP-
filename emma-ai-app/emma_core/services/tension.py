"""Staffing tension forecast, what-if, annual duty fairness.

Deterministic analytics (no LLM): risk score from leave, sick incidents,
public holidays and coverage gaps. Annual fairness: per duty type + rank,
max-min count across staff within fiscal year (HK default 1 Apr-31 Mar, configurable) must be <= 5 duties.
"""
from __future__ import annotations
from collections import Counter, defaultdict
from datetime import date as Date, timedelta
from ._common import as_date, iso, hk_today

MAX_DUTY_SPREAD = 5

def risk_level(score: float) -> str:
    return "high" if score >= 0.66 else "medium" if score >= 0.33 else "low"

def tension_forecast(*, start: Date, days: int = 42, leave: list[dict] | None = None,
                     incidents: list[dict] | None = None, holidays: set[Date] | None = None,
                     coverage: list[dict] | None = None, headcount: int = 0) -> dict:
    leave, incidents, holidays, coverage = leave or [], incidents or [], holidays or set(), coverage or []
    cells = []
    for i in range(days):
        d = start + timedelta(days=i)
        lv = sum(1 for r in leave if as_date(r.get("date_start") or r.get("date")) and as_date(r.get("date_start") or r.get("date")) <= d <= (as_date(r.get("date_end") or r.get("date_start") or r.get("date")) or d))
        sick = sum(1 for r in incidents if as_date(r.get("incident_date") or r.get("date")) == d)
        gaps = [c for c in coverage if as_date(c.get("date")) == d]
        gap = sum(max(0, int(c.get("required",0))-int(c.get("present",0))) for c in gaps)
        required = sum(int(c.get("required",0)) for c in gaps)
        ph = d in holidays
        base = max(headcount, required, 1)
        score = min(1.0, (lv*1.0 + sick*1.5 + gap*2.0) / base + (0.15 if ph else 0) + (0.1 if d.weekday()>=5 else 0))
        cells.append({"date": iso(d), "weekday": d.weekday(), "is_public_holiday": ph,
                      "leave_count": lv, "sick_count": sick, "coverage_gap": gap,
                      "required": required, "risk_score": round(score,3), "risk_level": risk_level(score),
                      "shifts": [{"shift_type": c.get("shift_type"), "required": c.get("required"), "present": c.get("present"),
                                  "gap": max(0,int(c.get("required",0))-int(c.get("present",0)))} for c in gaps]})
    return {"start": iso(start), "days": days, "cells": cells,
            "peak": max(cells, key=lambda c: c["risk_score"]) if cells else None}

def what_if(*, forecast: dict, headcount_change: int = 0, agency_rate_per_shift: float = 0,
            shift_hours: float = 8, hourly_cost: float = 0) -> dict:
    cells=[]
    for c in forecast["cells"]:
        gap = max(0, c["coverage_gap"] - headcount_change)
        score = min(1.0, max(0.0, c["risk_score"] - headcount_change*0.1))
        cells.append({**c, "coverage_gap": gap, "risk_score": round(score,3), "risk_level": risk_level(score)})
    total_gap = sum(c["coverage_gap"] for c in cells)
    return {"headcount_change": headcount_change, "cells": cells, "total_gap_shifts": total_gap,
            "estimated_agency_cost": round(total_gap*agency_rate_per_shift,2),
            "estimated_labour_cost_change": round(headcount_change*len(cells)*shift_hours*hourly_cost,2)}

def fiscal_year_bounds(on: Date, *, start_month: int = 4, start_day: int = 1) -> tuple[Date, Date]:
    """Hong Kong fiscal year default 1 Apr-31 Mar; configurable per facility."""
    start = Date(on.year, start_month, start_day)
    if on < start:
        start = Date(on.year-1, start_month, start_day)
    try:
        nxt = Date(start.year+1, start_month, start_day)
    except ValueError:
        nxt = Date(start.year+1, start_month, 28)
    return start, nxt - timedelta(days=1)

def annual_duty_fairness(cells: list[dict], staff: list[dict], *, max_spread: int = MAX_DUTY_SPREAD,
                         on: Date | None = None, fiscal_start_month: int = 4, fiscal_start_day: int = 1) -> dict:
    """cells: {staff_id, shift_type/duty, date}; staff: {id, rank}. Fiscal-year window (not rolling 12m)."""
    fy_start, fy_end = fiscal_year_bounds(on or hk_today(), start_month=fiscal_start_month, start_day=fiscal_start_day)
    cells = [c for c in cells if not c.get("date") or fy_start <= as_date(c.get("date")) <= fy_end]
    rank_of = {s["id"]: s.get("rank") or "unknown" for s in staff}
    counts: dict[tuple, Counter] = defaultdict(Counter)
    for c in cells:
        duty = c.get("shift_type") or c.get("duty")
        sid = c.get("staff_id")
        if duty and sid in rank_of:
            counts[(duty, rank_of[sid])][sid] += 1
    groups=[]; violations=[]
    by_rank: dict[str, list[str]] = defaultdict(list)
    for s in staff: by_rank[s.get("rank") or "unknown"].append(s["id"])
    duties = sorted({d for d,_ in counts})
    for duty in duties:
        for rank, ids in sorted(by_rank.items()):
            vals = {sid: counts.get((duty,rank),Counter()).get(sid,0) for sid in ids}
            if not any(vals.values()): continue
            mx, mn = max(vals.values()), min(vals.values())
            avg = sum(vals.values())/len(vals)
            g = {"duty": duty, "rank": rank, "staff_count": len(ids), "average": round(avg,2),
                 "max": mx, "min": mn, "spread": mx-mn, "max_spread_allowed": max_spread,
                 "within_limit": (mx-mn) <= max_spread, "counts": vals}
            groups.append(g)
            if not g["within_limit"]: violations.append(g)
    return {"fiscal_year_start": iso(fy_start), "fiscal_year_end": iso(fy_end), "max_spread_allowed": max_spread, "groups": groups, "violations": violations,
            "ok": not violations}

def _rows(client, table, facility_id):
    try:
        return client.table(table).select("*").eq("facility_id", facility_id).execute().data or []
    except Exception:
        return []

def forecast_for_facility(client, facility_id: str, start: Date | None = None, days: int = 42) -> dict:
    start = start or hk_today()
    staff = _rows(client, "staff", facility_id)
    holidays = {as_date(r.get("date")) for r in _rows(client,"calendar_days",facility_id)
                if r.get("day_type") in ("public_holiday","statutory_holiday")}
    holidays.discard(None)
    return tension_forecast(start=start, days=days, leave=_rows(client,"leave_requests",facility_id),
        incidents=_rows(client,"sl_incidents",facility_id), holidays=holidays, headcount=len(staff))

def annual_fairness_for_facility(client, facility_id: str, *, max_spread: int = MAX_DUTY_SPREAD,
                                 fiscal_start_month: int = 4, fiscal_start_day: int = 1) -> dict:
    staff = _rows(client, "staff", facility_id)
    # Facility config override if present
    for cfg in _rows(client, "facility_configs", facility_id):
        v = cfg.get("value") or cfg.get("config") or {}
        if isinstance(v, dict) and "fiscal_start_month" in v:
            fiscal_start_month = int(v["fiscal_start_month"]); fiscal_start_day = int(v.get("fiscal_start_day",1))
    cells=[]
    for a in _rows(client, "shift_assignments", facility_id):
        sh = a.get("shift") or {}
        cells.append({"staff_id": a.get("staff_id"), "shift_type": a.get("shift_type") or sh.get("shift_type"), "date": sh.get("date") or a.get("date")})
    # shift_assignments rows may not embed shift; duty may be in tasks
    return annual_duty_fairness(cells, staff, max_spread=max_spread, fiscal_start_month=fiscal_start_month, fiscal_start_day=fiscal_start_day)
