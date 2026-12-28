"""Pure output dataclasses returned by the solver - no DB or ortools types."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class SolvedAssignment:
    slot_id: str
    staff_id: str | None            # None => agency fill
    role: str | None
    is_agency: bool = False


@dataclass(frozen=True, slots=True)
class Violation:
    rule_code: str                  # constants.ViolationCode value
    slot_id: str | None
    message: str
    severity: str = "hard"


@dataclass(frozen=True, slots=True)
class SolverKpi:
    headcount_assigned: int = 0
    agency_count: int = 0
    ot_minutes: int = 0
    coverage_gap: int = 0
    ratio_breaches: int = 0
    deviation_from_baseline: int = 0
    fairness_spread_minutes: int = 0


@dataclass(frozen=True, slots=True)
class DeficitReport:
    """Why a roster cannot (fully) cover demand, in numbers a manager can act on.

    ``capacity_minutes`` is an upper bound, not a promise: per staff member it is
    the smaller of their hard max-period minutes (when capped) and the total
    minutes of demand slots they are eligible for. Rest/overlap rules can only
    lower what is actually schedulable, so ``capacity < demand`` proves a
    shortfall, while ``capacity >= demand`` does not prove feasibility.
    """

    staff_count: int = 0
    eligible_staff_count: int = 0
    demand_slots: int = 0
    demand_headcount: int = 0
    demand_minutes: int = 0
    capacity_minutes: int = 0
    contracted_minutes: int = 0
    uncapped_staff_count: int = 0
    slots_without_eligible_staff: int = 0
    agency_allowed_slots: int = 0
    leave_unavailable_days: int = 0
    locked_conflicts: tuple[str, ...] = ()
    rank_demand: tuple[tuple[str, int, int], ...] = ()  # (rank, headcount, eligible staff)

    @property
    def deficit_minutes(self) -> int:
        return max(0, self.demand_minutes - self.capacity_minutes)

    def messages(self) -> tuple[str, ...]:
        out: list[str] = []
        if self.staff_count == 0:
            out.append(
                "No active staff in this facility: AI rostering has nobody to "
                "assign. Add staff (or seed synthetic staff for a trial) first."
            )
        if self.demand_slots == 0:
            out.append(
                "No demand slots: the source manual roster has no working "
                "shifts in this period, so there is nothing to optimise. "
                "Create shifts (bulk assign) or seed synthetic demand first."
            )
        if self.demand_slots and self.slots_without_eligible_staff:
            out.append(
                f"{self.slots_without_eligible_staff} of {self.demand_slots} demand "
                "slot(s) have no eligible staff (rank/leave/shift-type rules)."
            )
        if self.deficit_minutes:
            out.append(
                f"Capacity deficit: demand {self.demand_minutes / 60:.1f}h vs "
                f"max-hours capacity {self.capacity_minutes / 60:.1f}h from "
                f"{self.eligible_staff_count} eligible staff "
                f"(short {self.deficit_minutes / 60:.1f}h before rest rules)."
            )
        elif self.demand_minutes:
            out.append(
                f"Demand {self.demand_headcount} headcount / "
                f"{self.demand_minutes / 60:.1f}h across {self.demand_slots} slot(s); "
                f"max-hours capacity {self.capacity_minutes / 60:.1f}h from "
                f"{self.eligible_staff_count} eligible staff."
            )
        out.extend(self.locked_conflicts)
        return tuple(out)

    def as_dict(self) -> dict:
        return {
            "staff_count": self.staff_count,
            "eligible_staff_count": self.eligible_staff_count,
            "demand_slots": self.demand_slots,
            "demand_headcount": self.demand_headcount,
            "demand_hours": round(self.demand_minutes / 60, 1),
            "capacity_hours": round(self.capacity_minutes / 60, 1),
            "contracted_hours": round(self.contracted_minutes / 60, 1),
            "deficit_hours": round(self.deficit_minutes / 60, 1),
            "uncapped_staff_count": self.uncapped_staff_count,
            "slots_without_eligible_staff": self.slots_without_eligible_staff,
            "agency_allowed_slots": self.agency_allowed_slots,
            "leave_unavailable_days": self.leave_unavailable_days,
            "locked_conflicts": list(self.locked_conflicts),
            "rank_demand": [
                {"rank": rank, "headcount": headcount, "eligible_staff": eligible}
                for rank, headcount, eligible in self.rank_demand
            ],
            "messages": list(self.messages()),
        }


@dataclass(frozen=True, slots=True)
class SolverResult:
    plan_mode: str                  # constants.PlanMode value
    label: str
    status: str                     # constants.SolveStatus value
    constraint_score: int
    hard_violation_count: int
    soft_penalty_total: int
    assignments: tuple[SolvedAssignment, ...] = ()
    violations: tuple[Violation, ...] = ()
    infeasible_reasons: tuple[str, ...] = ()
    kpi: SolverKpi = field(default_factory=SolverKpi)
    weights: dict | None = None
    diagnostics: DeficitReport | None = None
    # True when the elastic fallback relaxed a hard rule (locks / work-pattern
    # minimums / duty-spread cap) to return a partial roster instead of an
    # empty infeasible result. Partial rosters always carry hard violations,
    # so they can never pass the publish threshold.
    is_partial: bool = False
