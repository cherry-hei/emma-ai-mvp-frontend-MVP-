"""Deficit diagnostics + elastic partial-roster fallback (offline, no DB)."""
from __future__ import annotations

from datetime import date, timedelta

from emma_core.constants import PUBLISH_THRESHOLD, PlanMode, SolveStatus
from emma_core.solver.diagnostics import build_diagnostics
from emma_core.solver.inputs import (
    DemandSlot,
    LockedAssignment,
    SolverInputs,
    SolverLimits,
    StaffInput,
    WorkPatternInput,
)
from emma_core.solver.solve import build_and_solve, solve_plan

START = date(2027, 1, 4)  # Monday
LIM = SolverLimits(workers=1, seed=42, max_seconds=5)


def slot(i, day_offset=0, rank="CW", duration=480, agency=False):
    day = START + timedelta(days=day_offset)
    return DemandSlot(
        id=f"s{i}", date=day, day_index=day_offset, shift_type="A",
        start_min=420, end_min=900, cross_midnight=False,
        duration_min=duration, required_rank=rank, agency_allowed=agency,
    )


def make_inputs(staff=(), demand=(), days=7, **kw):
    return SolverInputs(
        facility_id="f", period_id="p", period_start=START,
        period_end=START + timedelta(days=days - 1),
        staff=tuple(staff), demand=tuple(demand), **kw,
    )


def test_empty_facility_reports_deficit_not_bare_infeasible():
    inputs = make_inputs(demand=[slot(i, i) for i in range(7)])
    result = solve_plan(inputs, PlanMode.A, LIM)
    assert result.diagnostics is not None
    assert result.diagnostics.staff_count == 0
    assert result.diagnostics.demand_slots == 7
    assert result.diagnostics.deficit_minutes == 7 * 480
    assert result.hard_violation_count == 7
    assert result.constraint_score < PUBLISH_THRESHOLD
    assert any("No active staff" in r for r in result.infeasible_reasons)
    assert any("Capacity deficit" in r for r in result.infeasible_reasons)


def test_no_demand_reports_nothing_to_optimise():
    staff = [StaffInput(id="cw1", rank="CW", employment_type="local_ft")]
    result = solve_plan(make_inputs(staff=staff), PlanMode.B, LIM)
    assert result.diagnostics.demand_slots == 0
    assert any("No demand slots" in r for r in result.infeasible_reasons)


def test_capacity_uses_max_hours_cap_vs_demand_hours():
    staff = [StaffInput(
        id="cw1", rank="CW", employment_type="local_ft",
        max_period_minutes=960, contracted_period_minutes=960,
    )]
    demand = [slot(i, i) for i in range(5)]  # 40h demand, 16h cap
    report = build_diagnostics(make_inputs(staff=staff, demand=demand))
    assert report.demand_minutes == 5 * 480
    assert report.capacity_minutes == 960
    assert report.deficit_minutes == 5 * 480 - 960
    assert report.rank_demand == (("CW", 5, 1),)


def test_work_pattern_minimum_infeasible_becomes_partial_roster():
    # Part-timer must work 5 days/week but only 2 demand days exist: strict
    # model is infeasible; elastic fallback must return the 2 assignments.
    staff = [StaffInput(
        id="pt1", rank="CW", employment_type="part_time",
        max_period_minutes=960, contracted_period_minutes=960,
        work_pattern=WorkPatternInput(weekly_work_days=(5, 5)),
    )]
    result = solve_plan(
        make_inputs(staff=staff, demand=[slot(0, 0), slot(1, 1)]),
        PlanMode.A, LIM,
    )
    assert result.status == SolveStatus.FEASIBLE
    assert result.is_partial
    assert len(result.assignments) == 2
    assert result.hard_violation_count > 0
    assert result.constraint_score < PUBLISH_THRESHOLD
    assert any("Weekly minimum" in r for r in result.infeasible_reasons)


def test_locked_conflict_becomes_partial_roster_with_report():
    staff = [
        StaffInput(id="cw1", rank="CW", employment_type="local_ft"),
        StaffInput(id="rn1", rank="RN", employment_type="local_ft",
                   is_audited_for_medication=True),
    ]
    inputs = make_inputs(
        staff=staff, demand=[slot(0, 0, rank="RN")], days=1,
        locks=(LockedAssignment(staff_id="cw1", slot_id="s0"),),
    )
    result = solve_plan(inputs, PlanMode.C, LIM)
    assert result.is_partial
    assert [a.staff_id for a in result.assignments] == ["rn1"]
    assert result.diagnostics.locked_conflicts
    assert any("Locked" in r for r in result.infeasible_reasons)
    assert result.constraint_score < PUBLISH_THRESHOLD


def test_all_three_plans_partial_instead_of_zero_score_empty():
    staff = [StaffInput(
        id="pt1", rank="CW", employment_type="part_time",
        work_pattern=WorkPatternInput(weekly_work_days=(5, 5)),
    )]
    results = build_and_solve(
        make_inputs(staff=staff, demand=[slot(0, 0)]), limits=LIM)
    assert len(results) == 3
    for result in results:
        assert result.status != SolveStatus.INFEASIBLE
        assert result.is_partial
        assert result.assignments
        assert result.diagnostics is not None


def test_feasible_roster_is_not_partial_and_carries_diagnostics():
    staff = [StaffInput(id="cw1", rank="CW", employment_type="local_ft")]
    result = solve_plan(
        make_inputs(staff=staff, demand=[slot(0, 0)], days=1),
        PlanMode.A, LIM,
    )
    assert not result.is_partial
    assert result.hard_violation_count == 0
    assert result.diagnostics.staff_count == 1
    assert result.diagnostics.deficit_minutes == 0
