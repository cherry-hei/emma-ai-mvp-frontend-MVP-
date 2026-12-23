"""Run the CP-SAT solver for one plan, or all three A/B/C plans."""
from __future__ import annotations

from dataclasses import asdict

from ..constants import PlanMode, SolveStatus
from . import scoring
from .inputs import SolverInputs, SolverLimits
from .model import apply_objective, build_model
from .objective import PLAN_LABELS, PLAN_WEIGHTS
from .results import SolverResult


def _infeasible(plan_mode, label, weights, reasons) -> SolverResult:
    return SolverResult(
        plan_mode=plan_mode, label=label, status=SolveStatus.INFEASIBLE,
        constraint_score=0, hard_violation_count=0, soft_penalty_total=0,
        infeasible_reasons=tuple(reasons), weights=asdict(weights),
    )


def _seed_naac(sm, limits, previous):
    """Solve the manual assignments first, including all derived variables.

    A partial hint alone can be lost to presolve on a six-week roster. Only
    tighten coverage when CP-SAT proves the source covers every requirement.
    """
    from ortools.sat.python import cp_model

    slots = sm.slot_by_id
    if not slots or any(len(s.source_staff) != s.required_count for s in slots.values()):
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
    if any(seed.Value(v) for v in slack):
        sm.model.ClearHints()
        return None
    sm.model.ClearHints()
    for i in range(len(sm.model.Proto().variables)):
        var = sm.model.GetIntVarFromProtoIndex(i)
        sm.model.AddHint(var, seed.Value(var))
    sm.model.Add(sum(slack) == 0)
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
    if sm.lock_errors:                       # contradictory locks => report, don't solve
        return _infeasible(plan_mode, label, weights, sm.lock_errors)

    apply_objective(sm, weights)
    seed = _seed_naac(sm, limits, previous) if inputs.naac else None
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = limits.max_seconds
    if seed is not None:
        solver.parameters.max_time_in_seconds = max(0.01, limits.max_seconds - seed.WallTime())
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
        return _infeasible(plan_mode, label, weights, [
            "Solver found no feasible assignment within the time limit "
            "(check locked assignments and staff max-hours)."])

    s, hard, soft = scoring.score(sm, solver, weights)
    violations = scoring.collect_violations(sm, solver)
    return SolverResult(
        plan_mode=plan_mode, label=label, status=solve_status,
        constraint_score=s, hard_violation_count=hard, soft_penalty_total=soft,
        assignments=tuple(scoring.extract_assignments(sm, solver)),
        violations=tuple(violations),
        infeasible_reasons=tuple(v.message for v in violations),
        kpi=scoring.build_kpi(sm, solver, inputs),
        weights=asdict(weights),
    )


def build_and_solve(inputs: SolverInputs, modes=None,
                    limits: SolverLimits | None = None) -> list[SolverResult]:
    """Solve the requested plan modes (default all three A/B/C)."""
    modes = list(modes) if modes else [PlanMode.A, PlanMode.B, PlanMode.C]
    plans = []
    for mode in modes:
        plans.append(solve_plan(inputs, mode, limits, previous=plans))
    return plans
