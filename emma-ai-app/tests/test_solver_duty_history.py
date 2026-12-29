"""Fiscal-year duty history feeding the solver's annual duty fairness.

load_inputs must populate SolverInputs.history_duty_counts from published
roster assignments in the facility's fiscal year (HK default 1 Apr-31 Mar)
before the period being optimised, so the solver can keep the per duty
type + rank spread <= max_duty_spread (default 5). Before this, the field
defaulted to () and the fairness term never fired on real data.
"""
from __future__ import annotations

from datetime import date

import pytest

from emma_core.constants import PlanMode
from emma_core.services import optimize
from emma_core.solver import DemandSlot, SolverInputs, SolverLimits, StaffInput, solve_plan
from tests.test_optimize_service import FakeSupabase, build_store

# build_store: facility f1, period p1 = 2026-07-01..02 (FY 2026-04-01..2027-03-31),
# staff rn1 (RN), cw1/cw2 (CW), demand duties A/P/N.


def add_period(store, period_id, start, end, *, facility_id="f1"):
    store.data.setdefault("roster_periods", []).append(
        {"id": period_id, "facility_id": facility_id,
         "period_start": start, "period_end": end})


def add_version(store, version_id, period_id, cells, *, status="published",
                created_at="2026-06-01T00:00:00", facility_id="f1"):
    """cells: (date, duty, staff_id[, assignment_status[, is_working]])"""
    store.data.setdefault("roster_versions", []).append(
        {"id": version_id, "facility_id": facility_id, "period_id": period_id,
         "version_type": "manual", "status": status, "created_at": created_at})
    for i, cell in enumerate(cells):
        day, duty, staff_id = cell[:3]
        assign_status = cell[3] if len(cell) > 3 else "assigned"
        is_working = cell[4] if len(cell) > 4 else True
        shift_id = f"{version_id}_s{i}"
        store.data.setdefault("shifts", []).append(
            {"id": shift_id, "facility_id": facility_id,
             "roster_version_id": version_id, "date": day, "shift_type": duty,
             "is_working": is_working})
        store.data.setdefault("shift_assignments", []).append(
            {"id": f"{version_id}_a{i}", "facility_id": facility_id,
             "shift_id": shift_id, "staff_id": staff_id, "status": assign_status})


def history_dict(store, **kw):
    inputs = optimize.load_inputs(store, "f1", "p1", **kw)
    return inputs, {(sid, duty): n for sid, duty, n in inputs.history_duty_counts}


def test_counts_published_fiscal_year_to_date_only():
    store = build_store()
    add_period(store, "p_jun", "2026-06-01", "2026-06-28")
    add_version(store, "v_jun", "p_jun", [
        ("2026-06-02", "P", "cw1"), ("2026-06-03", "P", "cw1"),
        ("2026-06-04", "p", "cw1"),                      # duty case-normalised
        ("2026-06-02", "P", "cw2"),
        ("2026-06-05", "N", "cw1"), ("2026-06-06", "N", "cw1"),
        ("2026-06-02", "A", "rn1"), ("2026-06-03", "A", "rn1"),
        ("2026-06-07", "P", "cw2", "cancelled"),         # not a duty worked
        ("2026-06-08", "DO", "cw1", "assigned", False),  # non-working cell
        ("2026-06-09", "P", "ghost"),                    # not active staff
    ])
    # Period straddling the fiscal-year start: only the in-year day counts.
    add_period(store, "p_edge", "2026-03-25", "2026-04-05")
    add_version(store, "v_edge", "p_edge", [
        ("2026-03-31", "P", "cw1"), ("2026-04-01", "P", "cw1"),
    ])
    # Draft / candidate versions are proposals, not duties worked.
    add_period(store, "p_may", "2026-05-01", "2026-05-28")
    add_version(store, "v_may_draft", "p_may",
                [("2026-05-02", "P", "cw2")] * 9, status="draft")
    # A later period in the same fiscal year must not leak into history
    # (the solver adds this period on top; future duties are not history).
    add_period(store, "p_aug", "2026-08-01", "2026-08-28")
    add_version(store, "v_aug", "p_aug", [("2026-08-02", "P", "cw2")] * 9)
    # Another facility's published roster never counts here.
    add_period(store, "p_other", "2026-06-01", "2026-06-28", facility_id="f2")
    add_version(store, "v_other", "p_other",
                [("2026-06-02", "P", "cw1")] * 9, facility_id="f2")

    inputs, counts = history_dict(store)
    assert inputs.max_duty_spread == 5
    assert counts[("cw1", "P")] == 4        # 3 in June + 1 on 1 Apr
    assert counts[("cw2", "P")] == 1
    assert counts[("cw1", "N")] == 2
    assert counts[("rn1", "A")] == 2
    # Zero-seeded for every demand duty so a duty with no history yet still
    # gets the <=5 spread applied within this period.
    for staff_id in ("rn1", "cw1", "cw2"):
        for duty in ("A", "P", "N"):
            assert (staff_id, duty) in counts
    assert counts[("cw2", "N")] == 0 and counts[("rn1", "P")] == 0
    assert ("ghost", "P") not in counts


def test_only_latest_published_version_per_period_counts():
    store = build_store()
    add_period(store, "p_jun", "2026-06-01", "2026-06-28")
    add_version(store, "v_old", "p_jun", [("2026-06-02", "P", "cw1")] * 7,
                created_at="2026-06-01T00:00:00")
    add_version(store, "v_new", "p_jun", [("2026-06-02", "P", "cw1")] * 2,
                created_at="2026-06-20T00:00:00")
    _, counts = history_dict(store)
    assert counts[("cw1", "P")] == 2


def test_facility_config_overrides_fiscal_year_and_spread():
    store = build_store()
    add_period(store, "p_feb", "2026-02-01", "2026-02-28")
    add_version(store, "v_feb", "p_feb", [("2026-02-02", "P", "cw1")] * 3)
    # Inactive config is ignored: Feb is before the HK fiscal year.
    store.data["facility_json_configs"] = [{
        "id": "cfg1", "facility_id": "f1", "config_key": "annual_duty_fairness",
        "active": False,
        "config_json": {"fiscal_start_month": 1, "fiscal_start_day": 1,
                        "max_duty_spread": 3},
    }]
    inputs, counts = history_dict(store)
    assert counts[("cw1", "P")] == 0 and inputs.max_duty_spread == 5

    store.data["facility_json_configs"][0]["active"] = True
    inputs, counts = history_dict(store)
    assert counts[("cw1", "P")] == 3 and inputs.max_duty_spread == 3


def test_invalid_fiscal_config_raises_instead_of_silent_default():
    store = build_store()
    store.data["facility_json_configs"] = [{
        "id": "cfg1", "facility_id": "f1", "config_key": "fiscal_year",
        "active": True,
        "config_json": {"fiscal_start_month": 2, "fiscal_start_day": 31},
    }]
    with pytest.raises(ValueError):
        optimize.load_inputs(store, "f1", "p1")


def test_period_at_fiscal_year_start_has_only_zero_seeds():
    fake = FakeSupabase()
    history, max_spread = optimize._history_duty_counts(
        fake, "f1", "p1", date(2026, 4, 1), ["cw1", "cw2"], {"P", "N"})
    assert max_spread == 5
    assert set(history) == {("cw1", "P", 0), ("cw1", "N", 0),
                            ("cw2", "P", 0), ("cw2", "N", 0)}


def test_excluded_staff_get_no_history_entries():
    store = build_store()
    add_period(store, "p_jun", "2026-06-01", "2026-06-28")
    add_version(store, "v_jun", "p_jun", [("2026-06-02", "P", "cw2")] * 4)
    _, counts = history_dict(store, exclude_staff_ids=["cw2"])
    assert not any(sid == "cw2" for sid, _ in counts)
    assert counts[("cw1", "P")] == 0


def test_solver_steers_duties_to_under_loaded_rank_peer():
    # cw_a already did 10 P duties this fiscal year, cw_b none; with six P
    # slots to fill, annual fairness (spread <= 5) wants them on cw_b
    # (10 vs 6) rather than split evenly (13 vs 3).
    staff = [StaffInput(id=sid, rank="CW", employment_type="local_ft",
                        min_rest_minutes=660, contracted_period_minutes=3000)
             for sid in ("cw_a", "cw_b")]
    demand = [DemandSlot(id=f"s{i}", date=date(2026, 7, 1 + i), day_index=i,
                         shift_type="P", start_min=810, end_min=1290,
                         cross_midnight=False, duration_min=480,
                         required_rank="CW", agency_allowed=False)
              for i in range(6)]
    inputs = SolverInputs(
        facility_id="f", period_id="p",
        period_start=date(2026, 7, 1), period_end=date(2026, 7, 6),
        staff=tuple(staff), demand=tuple(demand),
        history_duty_counts=(("cw_a", "P", 10), ("cw_b", "P", 0)),
        max_duty_spread=5,
    )
    limits = SolverLimits(workers=1, seed=42, max_seconds=10)
    assigned = [a.staff_id for a in solve_plan(inputs, PlanMode.B, limits).assignments]
    assert len(assigned) == 6
    # The spread term is a soft penalty weighed against period load fairness,
    # so it steers duties to cw_b without necessarily giving cw_b all six.
    from dataclasses import replace
    baseline = [a.staff_id for a in solve_plan(
        replace(inputs, history_duty_counts=()), PlanMode.B, limits).assignments]
    assert assigned.count("cw_b") > baseline.count("cw_b")
