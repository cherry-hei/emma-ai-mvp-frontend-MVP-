"""Run the CP-SAT solver for one plan, or all three A/B/C plans."""
from __future__ import annotations

import time
from dataclasses import asdict

from ..constants import PlanMode, SolveStatus
from . import scoring
from .diagnostics import build_diagnostics
from .inputs import SolverInputs, SolverLimits
from .model import apply_objective, build_model
from .objective import PLAN_LABELS, PLAN_WEIGHTS
from .results import SolverResult


def _infeasible(plan_mode, label, weights, reasons, diagnostics=None) -> SolverResult:
    reasons = tuple(dict.fromkeys(reasons))
    return SolverResult(
        plan_mode=plan_mode, label=label, status=SolveStatus.INFEASIBLE,
        constraint_score=0, hard_violation_count=0, soft_penalty_total=0,
        infeasible_reasons=reasons, weights=asdict(weights),
        diagnostics=diagnostics,
    )


def _result_from(sm, solver, *, plan_mode, label, weights, status,
                 diagnostics, is_partial, extra_reasons=()) -> SolverResult:
    s, hard, soft = scoring.score(sm, solver, weights)
    violations = scoring.collect_violations(sm, solver)
    reasons = tuple(dict.fromkeys(
        [*extra_reasons, *(v.message for v in violations)]))
    return SolverResult(
        plan_mode=plan_mode, label=label, status=status,
        constraint_score=s, hard_violation_count=hard, soft_penalty_total=soft,
        assignments=tuple(scoring.extract_assignments(sm, solver)),
        violations=tuple(violations),
        infeasible_reasons=reasons,
        kpi=scoring.build_kpi(sm, solver, sm.inputs),
        weights=asdict(weights),
        diagnostics=diagnostics,
        is_partial=is_partial,
    )


def _elastic_fallback(inputs, plan_mode, label, weights, limits, diagnostics,
                      cause: str) -> SolverResult:
    """Re-solve with locks / work-pattern minimums / duty-spread cap relaxed
    to penalised slack, so the manager gets a partial roster plus a deficit
    report instead of a 0-score empty infeasible option."""
    from ortools.sat.python import cp_model

    sm = build_model(inputs, elastic=True)
    apply_objective(sm, weights)
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = max(1.0, limits.max_seconds)
    solver.parameters.num_search_workers = limits.workers
    solver.parameters.random_seed = limits.seed
    status = solver.Solve(sm.model)
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return _infeasible(
            plan_mode, label, weights,
            [cause, "Elastic fallback also found no partial roster within "
                    "the time limit.", *diagnostics.messages()],
            diagnostics=diagnostics,
        )
    return _result_from(
        sm, solver, plan_mode=plan_mode, label=label, weights=weights,
        status=SolveStatus.FEASIBLE, diagnostics=diagnostics, is_partial=True,
        extra_reasons=(
            cause,
            "Partial roster: hard rules listed below were relaxed; "
            "this option is not publishable until the deficit is fixed.",
            *diagnostics.messages(),
        ),
    )


def _fill_open_posts(sm, limits, seed, slack):
    """Move only the people who can take an open post, until nothing is short."""
    from ortools.sat.python import cp_model

    movable = {staff.id for key, gap in sm.gap.items() if seed.Value(gap)
               for staff in sm.eligible_by_slot[key]}
    if not movable:
        return seed
    model = sm.model.Clone()
    _hint_all(model, seed)
    for (sid, _), var in sm.x.items():
        if sid not in movable:
            model.Add(var == seed.Value(var))
    model.Minimize(sum(slack))
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = limits.max_seconds / 2
    # Assume nothing is short first, which is quick even on one core.
    solver.parameters.optimize_with_core = True
    solver.parameters.num_search_workers = 1
    solver.parameters.cp_model_presolve = False
    solver.parameters.linearization_level = 0
    solver.parameters.symmetry_level = 0
    solver.parameters.random_seed = limits.seed
    if solver.Solve(model) not in (cp_model.FEASIBLE, cp_model.OPTIMAL):
        return seed
    return solver


def _hint_all(model, solution):
    model.ClearHints()
    for i in range(len(model.Proto().variables)):
        var = model.GetIntVarFromProtoIndex(i)
        model.AddHint(var, solution.Value(var))


def _seed_naac(sm, limits, previous):
    """Solve the manual assignments first, including all derived variables.

    A partial hint alone can be lost to presolve on a six-week roster. The
    result may never fall shorter than the source it started from.
    """
    from ortools.sat.python import cp_model

    slots = sm.slot_by_id
    if not any(s.source_staff for s in slots.values()):
        return None
    if any(len(s.source_staff) > s.required_count for s in slots.values()):
        return None
    if any((sid, s.id) not in sm.x for s in slots.values() for sid in s.source_staff):
        return None
    for (sid, key), var in sm.x.items():
        sm.model.AddHint(var, int(sid in slots[key].source_staff))
    seed = cp_model.CpSolver()
    seed.parameters.fix_variables_to_their_hinted_value = True
    seed.parameters.max_time_in_seconds = min(2, limits.max_seconds / 4)
    seed.parameters.num_search_workers = 1
    if seed.Solve(sm.model) not in (cp_model.FEASIBLE, cp_model.OPTIMAL):
        sm.model.ClearHints()
        return None
    slack = [*sm.gap.values(), *sm.staffing_short.values(), *sm.ratio_short.values()]
    seed = _fill_open_posts(sm, limits, seed, slack)
    _hint_all(sm.model, seed)
    sm.model.Add(sum(slack) <= sum(seed.Value(v) for v in slack))
    # Distinguish visible duties, not permutations of identical slot IDs.
    for plan in previous:
        if not plan.assignments or plan.hard_violation_count:
            continue
        cells = {(a.staff_id, slots[a.slot_id].date, slots[a.slot_id].shift_type)
                 for a in plan.assignments if a.staff_id}
        if cells:
            same = [var for (sid, key), var in sm.x.items()
                    if (sid, slots[key].date, slots[key].shift_type) in cells]
            sm.model.Add(sum(same) < len(cells))
    return seed


def solve_plan(inputs: SolverInputs, plan_mode: PlanMode,
               limits: SolverLimits | None = None, *, previous=()) -> SolverResult:
    from ortools.sat.python import cp_model

    limits = limits or SolverLimits()
    weights = PLAN_WEIGHTS[plan_mode]
    label = PLAN_LABELS[plan_mode]

    sm = build_model(inputs)
    diagnostics = build_diagnostics(inputs, sm.lock_errors)
    if sm.lock_errors:                       # contradictory locks => partial roster + report
        return _elastic_fallback(
            inputs, plan_mode, label, weights, limits, diagnostics,
            "Locked assignments conflict: " + "; ".join(sm.lock_errors),
        )

    apply_objective(sm, weights)
    started = time.monotonic()
    seed = _seed_naac(sm, limits, previous) if inputs.naac else None
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = limits.max_seconds
    if seed is not None:
        solver.parameters.max_time_in_seconds = max(0.01, limits.max_seconds - (time.monotonic() - started))
        solver.parameters.cp_model_presolve = False
        solver.parameters.linearization_level = 0
        solver.parameters.symmetry_level = 0
    solver.parameters.num_search_workers = limits.workers
    solver.parameters.random_seed = limits.seed
    status = solver.Solve(sm.model)
    if seed is not None and status in (cp_model.UNKNOWN, cp_model.INFEASIBLE):
        # A second distinct solution is optional. The checked incumbent
        # remains feasible under all original hard constraints.
        solver, status = seed, cp_model.FEASIBLE

    if status == cp_model.OPTIMAL:
        solve_status = SolveStatus.OPTIMAL
    elif status == cp_model.FEASIBLE:
        solve_status = SolveStatus.FEASIBLE
    else:
        cause = (
            "Solver proved no feasible assignment exists under the hard rules."
            if status == cp_model.INFEASIBLE else
            "Solver found no feasible assignment within the time limit."
        )
        return _elastic_fallback(
            inputs, plan_mode, label, weights, limits, diagnostics, cause)

    return _result_from(
        sm, solver, plan_mode=plan_mode, label=label, weights=weights,
        status=solve_status, diagnostics=diagnostics, is_partial=False,
        # A feasible-but-short roster (coverage gap slack) still needs the
        # deficit numbers in front of the manager, not only in diagnostics.
        extra_reasons=diagnostics.messages() if (
            diagnostics.deficit_minutes or diagnostics.staff_count == 0
            or diagnostics.demand_slots == 0
            or diagnostics.slots_without_eligible_staff
        ) else (),
    )


def build_and_solve(inputs: SolverInputs, modes=None,
                    limits: SolverLimits | None = None) -> list[SolverResult]:
    """Solve the requested plan modes (default all three A/B/C)."""
    modes = list(modes) if modes else [PlanMode.A, PlanMode.B, PlanMode.C]
    plans = []
    for mode in modes:
        plans.append(solve_plan(inputs, mode, limits, previous=plans))
    return plans
