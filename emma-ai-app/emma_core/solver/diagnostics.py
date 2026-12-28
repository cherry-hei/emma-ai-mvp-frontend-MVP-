"""Deficit diagnostics: explain *why* A/B/C cannot cover demand, in numbers.

Pure and DB-free like the rest of the solver package. Computed from the same
``SolverInputs`` the model consumes, so the report can be attached to every
result (feasible, partial or infeasible) instead of a bare "infeasible".
"""
from __future__ import annotations

from collections import defaultdict

from .inputs import SolverInputs
from .model import eligible
from .results import DeficitReport


def build_diagnostics(
    inputs: SolverInputs, locked_conflicts=()
) -> DeficitReport:
    eligible_by_slot = {
        slot.id: [s for s in inputs.staff if eligible(s, slot, inputs)]
        for slot in inputs.demand
    }
    eligible_staff_ids = {
        s.id for staff in eligible_by_slot.values() for s in staff
    }

    # Capacity upper bound per staff member: hard max-period cap when set,
    # otherwise bounded by the eligible demand they could ever take.
    eligible_minutes: dict[str, int] = defaultdict(int)
    for slot in inputs.demand:
        for staff in eligible_by_slot[slot.id]:
            eligible_minutes[staff.id] += slot.duration_min
    capacity = 0
    contracted = 0
    uncapped = 0
    for staff in inputs.staff:
        if staff.id not in eligible_staff_ids:
            continue
        contracted += max(0, staff.contracted_period_minutes)
        if staff.max_period_minutes and staff.max_period_minutes > 0:
            capacity += min(staff.max_period_minutes, eligible_minutes[staff.id])
        else:
            uncapped += 1
            capacity += eligible_minutes[staff.id]

    rank_headcount: dict[str, int] = defaultdict(int)
    rank_eligible: dict[str, set[str]] = defaultdict(set)
    for slot in inputs.demand:
        ranks = [
            value.strip()
            for value in (slot.required_rank or "").split("|")
            if value.strip()
        ] or ["any"]
        for rank in ranks:
            rank_headcount[rank] += slot.required_count
            rank_eligible[rank].update(s.id for s in eligible_by_slot[slot.id])

    return DeficitReport(
        staff_count=len(inputs.staff),
        eligible_staff_count=len(eligible_staff_ids),
        demand_slots=len(inputs.demand),
        demand_headcount=sum(slot.required_count for slot in inputs.demand),
        demand_minutes=sum(
            slot.duration_min * slot.required_count for slot in inputs.demand
        ),
        capacity_minutes=capacity,
        contracted_minutes=contracted,
        uncapped_staff_count=uncapped,
        slots_without_eligible_staff=sum(
            1 for staff in eligible_by_slot.values() if not staff
        ),
        agency_allowed_slots=sum(
            1 for slot in inputs.demand if slot.agency_allowed
        ),
        leave_unavailable_days=len(inputs.leave_unavailable),
        locked_conflicts=tuple(dict.fromkeys(locked_conflicts)),
        rank_demand=tuple(
            (rank, rank_headcount[rank], len(rank_eligible[rank]))
            for rank in sorted(rank_headcount)
        ),
    )
