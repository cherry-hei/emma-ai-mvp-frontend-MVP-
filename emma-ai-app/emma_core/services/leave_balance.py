"""Fiscal-year AL/DO balance for the staff app (issue #19).

Used/pending are computed from the staff member's own `leave_requests`,
clipped to the fiscal year (Hong Kong default 1 Apr-31 Mar, configurable).
Entitlement is *configured*, never invented:

1. facility config `leave_entitlements` in `facility_json_configs`
   ({"AL": 14, "DO": 52, "fiscal_start_month": 4, "fiscal_start_day": 1}),
2. `leave_rules` in `rule_definitions`
   ({"al_entitlement_days": 14, "do_entitlement_days": 52, ...}),
3. deployment settings LEAVE_AL_ENTITLEMENT_DAYS / LEAVE_DO_ENTITLEMENT_DAYS
   (0 = unconfigured).

When no entitlement is configured the response says so (`entitlement: null`,
`remaining: null`, `entitlement_source: "unconfigured"`) instead of showing a
fabricated remaining figure. Per-period `leave_balances.opening_balance` rows
are deliberately NOT summed here: they are per-roster-cycle allowances (seeded
AL=12 per cycle), so summing them across a fiscal year would multiply the
entitlement by the number of cycles.
"""
from __future__ import annotations

from datetime import date as Date

from ._common import as_date, hk_today, iso
from .tension import fiscal_year_bounds

TYPES = ("AL", "DO")
USED_STATES = ("approved",)
PENDING_STATES = ("pending", "reviewed")


def _num(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _facility_entitlements(client, facility_id: str) -> tuple[dict, str | None]:
    """(config dict, source) from facility config, then leave_rules."""
    try:
        rows = (client.table("facility_json_configs").select("*")
                .eq("facility_id", facility_id)
                .eq("config_key", "leave_entitlements")
                .eq("active", True).execute().data)
    except Exception:  # noqa: BLE001 - config absence must not break the read
        rows = []
    if rows and isinstance(rows[0].get("config_json"), dict):
        return rows[0]["config_json"], "facility_config"
    try:
        rules = (client.table("rule_definitions").select("*")
                 .eq("rule_code", "leave_rules").execute().data)
    except Exception:  # noqa: BLE001
        rules = []
    candidates = [
        r for r in rules
        if r.get("active", True) and r.get("facility_id") in (None, facility_id)
        and isinstance(r.get("config_json"), dict)
        and any(k in r["config_json"] for k in (
            "al_entitlement_days", "do_entitlement_days",
            "annual_leave_entitlement_days", "day_off_entitlement_days"))
    ]
    candidates.sort(key=lambda r: (r.get("facility_id") == facility_id,
                                   int(r.get("config_version") or 1)),
                    reverse=True)
    if candidates:
        return candidates[0]["config_json"], "leave_rules"
    return {}, None


def _entitlement(config: dict, leave_type: str) -> float | None:
    keys = {
        "AL": ("AL", "al", "al_entitlement_days",
               "annual_leave_entitlement_days", "annual_leave_days"),
        "DO": ("DO", "do", "do_entitlement_days",
               "day_off_entitlement_days", "day_off_days"),
    }[leave_type]
    for key in keys:
        value = _num(config.get(key))
        if value is not None:
            return value
    return None


def _settings_entitlement(leave_type: str) -> float | None:
    from ..config import settings
    attr = ("leave_al_entitlement_days" if leave_type == "AL"
            else "leave_do_entitlement_days")
    return _num(getattr(settings, attr, 0))


def _clip_days(row: dict, start: Date, end: Date) -> int:
    try:
        req_start, req_end = as_date(row["date_start"]), as_date(row["date_end"])
    except Exception:  # noqa: BLE001 - a malformed row contributes nothing
        return 0
    lo, hi = max(req_start, start), min(req_end, end)
    return (hi - lo).days + 1 if hi >= lo else 0


def _clean(number: float) -> float | int:
    return int(number) if float(number).is_integer() else round(number, 2)


def leave_balance(client, facility_id: str, staff_id: str, *,
                  on: Date | None = None) -> dict:
    config, source = _facility_entitlements(client, facility_id)
    from ..config import settings
    start_month = int(config.get("fiscal_start_month")
                      or getattr(settings, "fiscal_start_month", 4) or 4)
    start_day = int(config.get("fiscal_start_day")
                    or getattr(settings, "fiscal_start_day", 1) or 1)
    fy_start, fy_end = fiscal_year_bounds(
        on or hk_today(), start_month=start_month, start_day=start_day)

    rows = (client.table("leave_requests").select("*")
            .eq("facility_id", facility_id).eq("staff_id", staff_id)
            .execute().data)

    balances = {}
    for leave_type in TYPES:
        used = sum(_clip_days(r, fy_start, fy_end) for r in rows
                   if r.get("leave_type") == leave_type
                   and r.get("status") in USED_STATES)
        pending = sum(_clip_days(r, fy_start, fy_end) for r in rows
                      if r.get("leave_type") == leave_type
                      and r.get("status") in PENDING_STATES)
        entitlement = _entitlement(config, leave_type)
        entitlement_source = source if entitlement is not None else None
        if entitlement is None:
            entitlement = _settings_entitlement(leave_type)
            entitlement_source = "deployment_settings" if entitlement else None
        balances[leave_type] = {
            "leave_type": leave_type,
            "entitlement": _clean(entitlement) if entitlement else None,
            "entitlement_source": entitlement_source or "unconfigured",
            "used": used,
            "pending": pending,
            # Remaining after approved use; pending is shown separately so a
            # request awaiting decision is not double-counted as spent.
            "remaining": (_clean(entitlement - used)
                          if entitlement is not None else None),
            "remaining_after_pending": (
                _clean(entitlement - used - pending)
                if entitlement is not None else None),
        }
    return {
        "staff_id": staff_id,
        "fiscal_year_start": iso(fy_start),
        "fiscal_year_end": iso(fy_end),
        "balances": balances,
        # Flat AL/DO mirrors for simple clients.
        "AL": balances["AL"],
        "DO": balances["DO"],
    }
