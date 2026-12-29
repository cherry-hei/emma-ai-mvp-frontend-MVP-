"""Pure, offline tests for the CP-SAT rostering engine - no DB, no Supabase.

Determinism: every solve uses SolverLimits(workers=1, seed=42) so results are
reproducible (multi-worker search is non-deterministic even with a fixed seed).
"""
from __future__ import annotations

from datetime import date

from emma_core.constants import PUBLISH_THRESHOLD, PlanMode, SolveStatus
from emma_core.solver import (
    BaselineCell,
    DemandSlot,
    LockedAssignment,
    SolverInputs,
    SolverLimits,
    StaffInput,
    build_and_solve,
    solve_plan,
)
from emma_core.solver.timeutils import absolute_interval, intervals_conflict

LIM = SolverLimits(workers=1, seed=42, max_seconds=5)
AUDIT = {"RN", "EN", "HW"}

# shift clocks (minutes)
A = (420, 900, False)     # 07:00–15:00
P = (810, 1290, False)    # 13:30–21:30
N = (1290, 420, True)     # 21:30–07:00 (+1)


def slot(sid, di, st, clock, rank, cnt=1, agency=True):
    s, e, cross = clock
    dur = (1440 - s) + e if (cross or e <= s) else e - s
    return DemandSlot(id=sid, date=date(2026, 7, 1 + di), day_index=di, shift_type=st,
                      start_min=s, end_min=e, cross_midnight=cross, duration_min=dur,
                      unit_id=None, required_rank=rank, required_count=cnt,
                      requires_medication=(rank in AUDIT), agency_allowed=agency)


def person(pid, rank, *, rest=660, contract=3000, maxp=0, audited=False):
    return StaffInput(id=pid, rank=rank, employment_type="local_ft",
                      is_audited_for_medication=audited, min_rest_minutes=rest,
                      contracted_period_minutes=contract, max_period_minutes=maxp)


def inputs(staff, demand, *, days=2, **kw):
    return SolverInputs(facility_id="f", period_id="p", period_start=date(2026, 7, 1),
                        period_end=date(2026, 7, days), staff=tuple(staff),
                        demand=tuple(demand), **kw)


def test_naac_seed_covers_duties_without_overriding_approved_cells_or_audit():
    from dataclasses import replace
    from emma_core.solver.inputs import DutyTask
    from emma_core.solver.model import eligible

    staff, demand = [], []
    for rank, codes in {
        "WA": ["A7"] * 3 + ["P2"] * 4 + ["N10"] * 2,
        "WW": ["A7#", "A7", "A7"],
        "SW": ["A230#", "A1", "A1"],
        "RN": ["A7"],
        "HW": ["P2"],
    }.items():
        for i, code in enumerate(codes):
            sid = f"{rank}{i}"
            staff.append(person(sid, rank))
            clock = {"P2": P, "N10": N}.get(code, (480, 960, False))
            shift = slot(sid, 0, code, clock, rank, agency=False)
            demand.append(replace(shift, source_staff=(sid,), requires_medication=False))
    day = demand[0].date
    data = inputs(staff, demand, days=1, naac=True, cell_locks=(("WA0", day, "P2"),))
    for result in build_and_solve(data, limits=LIM):
        assert result.status in (SolveStatus.OPTIMAL, SolveStatus.FEASIBLE)
        assert result.hard_violation_count == 0
        assert len(result.assignments) == len(demand)
        assert any(a.staff_id == "WA0" and a.slot_id in {"WA3", "WA4", "WA5", "WA6"}
                   for a in result.assignments)
    hw = staff[-1]
    task = DutyTask(hw.id, "med", "id", requires_audit=True)
    assert eligible(hw, demand[-1], data)
    assert not eligible(hw, replace(demand[-1], tasks=(task,)), data)
    off = replace(data, cell_locks=(("HW0", day, None),))
    assert solve_plan(off, PlanMode.A, LIM).hard_violation_count > 0


def _no_conflict(res, demand, rest=660):
    by_slot = {d.id: d for d in demand}
    per_staff: dict[str, list] = {}
    for a in res.assignments:
        if a.staff_id:
            per_staff.setdefault(a.staff_id, []).append(by_slot[a.slot_id])
    for sls in per_staff.values():
        for i in range(len(sls)):
            for j in range(i + 1, len(sls)):
                ia = absolute_interval(sls[i].day_index, sls[i].start_min, sls[i].end_min, sls[i].cross_midnight)
                ib = absolute_interval(sls[j].day_index, sls[j].start_min, sls[j].end_min, sls[j].cross_midnight)
                if intervals_conflict(ia, ib, rest):
                    return False
    return True


def test_hard_constraints_hold():
    staff = [person("rn1", "RN", audited=True), person("cw1", "CW"), person("cw2", "CW")]
    demand = []
    for di in (0, 1):
        demand += [slot(f"rnA{di}", di, "A", A, "RN"),
                   slot(f"cwP{di}", di, "P", P, "CW"),
                   slot(f"cwN{di}", di, "N", N, "CW")]
    for res in build_and_solve(inputs(staff, demand), limits=LIM):
        assert res.status in (SolveStatus.OPTIMAL, SolveStatus.FEASIBLE)
        assert res.hard_violation_count == 0 and res.kpi.coverage_gap == 0
        # #7 eligibility: RN slots filled by the RN, never by a CW
        for a in res.assignments:
            if a.slot_id.startswith("rnA") and not a.is_agency:
                assert a.staff_id == "rn1"
        # #1 / #5 overlap + rest
        assert _no_conflict(res, demand), f"conflict in plan {res.plan_mode}"


def test_max_hours_respected():
    # one CW, capped at a single shift; two shifts exist -> the second goes to agency
    staff = [person("cw1", "CW", maxp=480, contract=480)]
    demand = [slot("d0", 0, "A", A, "CW"), slot("d1", 1, "A", A, "CW")]
    res = solve_plan(inputs(staff, demand), PlanMode.A, LIM)
    worked = sum(480 for a in res.assignments if a.staff_id == "cw1")
    assert worked <= 480                       # #6 hard cap
    assert res.hard_violation_count == 0       # agency covers the rest
    assert res.kpi.agency_count == 1


def test_leave_blocks_assignment():
    staff = [person("cw1", "CW"), person("cw2", "CW")]
    demand = [slot("d0", 0, "P", P, "CW")]
    inp = inputs(staff, demand, days=1, leave_unavailable=frozenset({("cw1", date(2026, 7, 1))}))
    res = solve_plan(inp, PlanMode.C, LIM)
    assert res.hard_violation_count == 0
    assert all(a.staff_id != "cw1" for a in res.assignments)   # #2 leave respected


def test_abc_differ_in_expected_direction():
    # One CW slot; the only local CW requested that day off. Honoring the request
    # forces an agency fill. Cost mode assigns the staffer anyway (avoids agency);
    # satisfaction mode honors the day off (uses agency); balanced sits between.
    # A single staffer means no fairness spread to muddy the agency-vs-request call.
    staff = [person("cw1", "CW")]
    demand = [slot("sP", 0, "P", P, "CW")]
    base = [BaselineCell("cw1", date(2026, 7, 1), "OFF", False)]
    a, b, c = build_and_solve(inputs(staff, demand, days=1, baseline=tuple(base)), limits=LIM)
    res = {r.plan_mode: r for r in (a, b, c)}
    A_, B_, C_ = res[PlanMode.A], res[PlanMode.B], res[PlanMode.C]
    # satisfaction honors the request most; cost honors it least
    assert B_.kpi.deviation_from_baseline <= C_.kpi.deviation_from_baseline <= A_.kpi.deviation_from_baseline
    # cost avoids agency most; satisfaction leans on it most
    assert A_.kpi.agency_count <= C_.kpi.agency_count <= B_.kpi.agency_count
    # and cost vs satisfaction are genuinely different plans
    assert A_.kpi.agency_count < B_.kpi.agency_count


def test_infeasible_scenario_returns_reasons():
    # need 2 RN on a night, only 1 RN, agency banned that night -> unavoidable gap
    staff = [person("rn1", "RN", audited=True)]
    demand = [slot("n0", 0, "N", N, "RN", cnt=2, agency=False)]
    res = solve_plan(inputs(staff, demand, days=1), PlanMode.C, LIM)
    assert res.hard_violation_count >= 1
    assert res.constraint_score < PUBLISH_THRESHOLD
    assert res.infeasible_reasons
    assert any("Coverage" in r or "coverage" in r for r in res.infeasible_reasons)


def test_locked_conflict_is_partial_not_empty_infeasible():
    # Elastic fallback: conflicting locks relax to a partial roster with a
    # deficit report instead of a 0-score empty infeasible option. The hard
    # violation keeps it below the publish threshold.
    staff = [person("cw1", "CW")]
    demand = [slot("sA", 0, "A", A, "CW"), slot("sP", 0, "P", P, "CW")]   # overlap
    locks = (LockedAssignment("cw1", "sA", True), LockedAssignment("cw1", "sP", True))
    res = solve_plan(inputs(staff, demand, days=1, locks=locks), PlanMode.C, LIM)
    assert res.is_partial
    assert res.assignments
    assert res.hard_violation_count > 0
    assert res.constraint_score < PUBLISH_THRESHOLD
    assert any("Locked" in r or "lock" in r for r in res.infeasible_reasons)


def test_empty_demand_scores_100():
    staff = [person("cw1", "CW")]
    for res in build_and_solve(inputs(staff, [], days=1), limits=LIM):
        assert res.constraint_score == 100
        assert res.hard_violation_count == 0
        assert res.assignments == ()


def test_naac_night_needs_two_people():
    staff = [person(str(i), "WA", rest=0) for i in range(4)]
    evening = slot("pm", 0, "P2", (840, 1320, False), "WA", cnt=2, agency=False)

    def short(count):
        night = slot("n", 0, "N10", (1320, 420, True), "WA", cnt=count, agency=False)
        data = inputs(staff, [evening, night], days=1, naac=True)
        result = solve_plan(data, PlanMode.A, LIM)
        return any("18:00 to 07:00" in v.message for v in result.violations)

    assert short(1)
    assert not short(2)


def test_thin_nights_get_open_posts_that_the_solver_fills():
    from dataclasses import replace
    from emma_core.services.optimize import _night_posts

    definition = {"start_time": "22:00", "end_time": "07:00", "cross_midnight": True}
    staff = [person(str(i), "WA", rest=0) for i in range(6)]
    clock = (1320, 420, True)
    nights = [replace(slot(f"n{di}{i}", di, "N10", clock, "WA", agency=False),
                      segments=(clock,), source_staff=(str(i),))
              for di, count in enumerate((1, 2)) for i in range(count)]
    day_only = replace(slot("am", 2, "A7", A, "WA", agency=False), segments=(A,), source_staff=("5",))
    demand = [*nights, day_only]
    posts = _night_posts(definition, demand)
    assert [p.day_index for p in posts] == [0, 2, 2]
    assert not _night_posts(definition, demand + posts)
    result = solve_plan(inputs(staff, demand + posts, days=3, naac=True), PlanMode.A, LIM)
    assert {p.id for p in posts} <= {a.slot_id for a in result.assignments if a.staff_id}


def test_naac_cannot_pin_a_forbidden_pair_or_work_during_carried_recovery():
    staff = [person("a", "WA", rest=0)]
    slots = [slot("d1", 0, "A130", A, "WA"), slot("d2", 1, "A230", P, "WA")]
    pins = tuple(LockedAssignment("a", s.id, True) for s in slots)
    normal = inputs(staff, slots, locks=pins)
    assert solve_plan(normal, PlanMode.A, LIM).status != SolveStatus.INFEASIBLE
    # Forbidden pair / carried recovery cannot both hold: elastic partial
    # roster, never publishable (hard violations, score below threshold).
    forbidden = solve_plan(inputs(staff, slots, locks=pins, naac=True),
                           PlanMode.A, LIM)
    assert forbidden.is_partial and forbidden.hard_violation_count > 0
    assert forbidden.constraint_score < PUBLISH_THRESHOLD
    prior = BaselineCell("a", date(2026, 6, 30), "A7N10", True)
    carried = inputs(staff, slots[:1], locks=pins[:1], naac=True, adjacent_cells=(prior,))
    carried_res = solve_plan(carried, PlanMode.A, LIM)
    assert carried_res.is_partial and carried_res.hard_violation_count > 0
    assert carried_res.constraint_score < PUBLISH_THRESHOLD


def test_naac_generated_recovery_uses_no_and_o_and_cannot_be_anonymous(monkeypatch):
    from emma_core.services import optimize

    staff = [person("a", "WA")]
    slots = [slot("n", 0, "G7N10", N, "WA")]
    data = inputs(staff, slots, days=3, naac=True, locks=(LockedAssignment("a", "n", True),))
    result = solve_plan(data, PlanMode.A, LIM)
    assert result.assignments and result.assignments[0].staff_id == "a"
    writes = []
    monkeypatch.setattr(optimize, "_insert_nonworking_cell",
                        lambda _, **kw: writes.append((kw["day"], kw["code"])))
    optimize._writeback_night_recovery(None, "f", "v", data, result.assignments, {"NO": {}, "O": {}})
    assert writes == [(date(2026, 7, 2), "NO"), (date(2026, 7, 3), "O")]
    empty = solve_plan(inputs([], slots, days=3, naac=True), PlanMode.A, LIM)
    assert not empty.assignments


def test_naac_explicit_evening_post_and_next_morning():
    from dataclasses import replace
    staff = [person(str(i), "WA", rest=0) for i in range(4)]
    evening = slot("e", 0, "A230", P, "WA")
    pm = slot("pm", 0, "P2", P, "WA", cnt=3)
    data = inputs(staff, [pm, evening], days=1, naac=True)
    ordinary = solve_plan(data, PlanMode.A, LIM)
    from emma_core.solver.inputs import DutyTask
    marked = replace(evening, tasks=(DutyTask("0", "e", "def"),))
    covered = solve_plan(replace(data, demand=(pm, marked)), PlanMode.A, LIM)
    assert ordinary.kpi.coverage_gap == covered.kpi.coverage_gap + 1
    next_day = slot("am", 1, "A7", A, "WA")
    locks = (LockedAssignment("0", "e", True), LockedAssignment("0", "am", True))
    blocked = inputs(staff, [marked, next_day], locks=locks, naac=True)
    blocked_res = solve_plan(blocked, PlanMode.A, LIM)
    assert blocked_res.is_partial and blocked_res.hard_violation_count > 0
    assert blocked_res.constraint_score < PUBLISH_THRESHOLD
