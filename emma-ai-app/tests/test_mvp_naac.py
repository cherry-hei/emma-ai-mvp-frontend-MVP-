"""NAAC config data and the rules it unblocks - MVP tasks 2.2, 2.3 and 4.1.

These three tasks were blocked from 30 Jul to 31 Jul on source files that were
reported delivered but never arrived. Cherry attached them to ClickUp 2.2 and 4.1
on 31 Jul; `README.md` records what was extracted and what was left out.

What is worth testing here is not that a CSV parses. It is that the two
independent descriptions of the same duty code agree:

  * the **grammar** the home applies (`A` = 8 hours, digits = start time, `s` =
    +30 minutes), implemented in `naac.derive_window`; and
  * the **sheet** the home maintains, 279 rows of code and clock time.

If those two drift, someone has mistyped a shift, and the first symptom would be
a payroll number that is quietly wrong for one person for one cycle. So the
cross-check is a test rather than a comment, and the known disagreements are
listed by name - a new one fails the build.
"""
from __future__ import annotations

import pytest

from datetime import date, timedelta
from dataclasses import replace

from emma_core.importers import naac
from emma_core.services import facility_config
from emma_core.services import roster
from emma_core.services.validation import (
    DEFAULT_SEQUENCE_POLICY,
    RosterSnapshot,
    _matches_any,
    evaluate_naac_staffing,
    evaluate_night_rules,
    evaluate_sequence_rules,
)

# The rule set migration 18 seeds for NAAC, kept here as a literal so the tests
# exercise the same shape the database will hold.
NAAC_SEQUENCE_CONFIG = {
    "max_consecutive_working_days": 8,
    "forbidden_before": [
        {"shift": ["AN", "A7N*", "G7SN*"], "forbidden": ["P*"],
         "reason": "A P shift the day before an AN double shift leaves too little rest."},
    ],
    "forbidden_after": [
        {"shift": ["A230*"], "required_tasks": ["e"],
         "forbidden": ["A7", "A7X", "A7S", "A7#"],
         "reason": "A7 cannot follow an A230 shift carrying E duty."},
    ],
    "no_consecutive": [
        {"task_pairs": [["e", "廚"]], "task_shift_patterns": {"e": ["A230*"]},
         "reason": "Kitchen duty and the A230 E-position cannot fall on consecutive days."},
    ],
}


def _naac_snapshot(shifts, assignments, *, staff_id="staff-1", tasks=(),
                   task_definitions=()) -> RosterSnapshot:
    return RosterSnapshot(
        facility_id="facility-naac",
        roster_version_id="version-1",
        period_id="period-1",
        period_start=date(2026, 8, 1),
        period_end=date(2026, 9, 11),
        facility={"id": "facility-naac", "code": "NAAC"},
        staff=({"id": staff_id, "rank": "PCW", "employment_type": "local_ft"},),
        shifts=tuple(shifts),
        assignments=tuple(assignments),
        task_assignments=tuple(tasks),
        task_definitions=tuple(task_definitions),
        rule_definitions=({
            "id": "rule-seq", "facility_id": "facility-naac",
            "rule_code": "shift_sequence", "severity": "hard", "active": True,
            "config_version": 1, "config_json": NAAC_SEQUENCE_CONFIG,
        },),
    )


def _day(offset: int) -> str:
    return str(date(2026, 8, 3) + timedelta(days=offset))


def _roster(*codes_by_offset, staff_id="staff-1"):
    """(offset, code) pairs -> the shifts and assignments a snapshot needs."""
    shifts, assignments = [], []
    for index, (offset, code) in enumerate(codes_by_offset):
        shift_id = f"shift-{index}"
        shifts.append({
            "id": shift_id, "date": _day(offset), "shift_type": code,
            "start_time": "07:00", "end_time": "15:00", "cross_midnight": False,
            "is_working": code not in {"NO", "O", "O,"},
        })
        assignments.append({
            "id": f"assign-{index}", "shift_id": shift_id, "staff_id": staff_id,
            "role": "PCW", "status": "assigned", "is_agency": False,
        })
    return shifts, assignments


def test_approved_duty_changes_invalidate_review_even_when_shifts_are_unchanged():
    from emma_core.services.validation import _snapshot_digest, evaluate_core_constraints

    source = _naac_snapshot(*_roster((0, "A9")))
    pin = dict(id="pin", date=_day(0), staff_id="staff-1", lock_type="pin", shift_type="A9")
    pinned = replace(source, cell_locks=(pin,))
    assert _snapshot_digest(source) != _snapshot_digest(pinned)
    assert not any(v["details"].get("lock_id") for v in evaluate_core_constraints(pinned))
    for change in (dict(shift_type="A7"), dict(lock_type="forbid", shift_type=None)):
        stale = replace(source, cell_locks=({**pin, **change},))
        assert any(v["details"].get("lock_id") == "pin" and v["severity"] == "hard"
                   for v in evaluate_core_constraints(stale))


# ── the code grammar (2.3) ───────────────────────────────────────────────────
@pytest.mark.parametrize(("code", "start", "end", "minutes"), [
    ("A7",      "07:00", "15:00", 480),    # letter A = 8h, digits = start
    ("A9",      "09:00", "17:00", 480),
    ("A1030",   "10:30", "18:30", 480),    # 4 digits are h:mm
    ("A610",    "06:10", "14:10", 480),
    ("A7s",     "07:00", "15:30", 510),    # s = +30 min
    ("A7x",     "07:00", "15:10", 490),    # x = +10 min
    ("A7v",     "07:00", "15:05", 485),    # v = +5 min
    ("B7",      "07:00", "16:00", 540),    # B = 9h
    ("G7",      "07:00", "14:00", 420),    # G = 7h
    ("G7s",     "07:00", "14:30", 450),
    ("P1",      "13:00", "22:00", 540),    # P ends at 22:00, whenever it starts
    ("P2",      "14:00", "22:00", 480),
    ("N10",     "22:00", "07:00", 540),    # N counts from noon
    ("N1015",   "22:15", "07:15", 540),
])
def test_the_grammar_reads_a_duty_code(code, start, end, minutes):
    window = naac.derive_window(code)
    assert window is not None, f"{code} was not recognised"
    assert (window.start, window.end) == (start, end)
    assert window.paid_minutes == minutes


def test_the_duty_supervisor_marker_does_not_change_the_hours():
    """`#` is a responsibility, not a longer shift."""
    plain, duty = naac.derive_window("A7"), naac.derive_window("A7#")
    assert duty.duty_supervisor is True
    assert plain.duty_supervisor is False
    assert (duty.start, duty.end, duty.paid_minutes) == (
        plain.start, plain.end, plain.paid_minutes)


def test_a_combined_code_is_two_windows_not_one_long_one():
    """A7N10 is 07:00-15:00 and 22:00-07:00 - 17 paid hours across a 24-hour
    envelope, not the 24 hours the envelope would suggest."""
    window = naac.derive_window("A7N10")
    assert window.segments == (
        {"start": "07:00", "end": "15:00"},
        {"start": "22:00", "end": "07:00"},
    )
    assert window.paid_minutes == 17 * 60


def test_a_sleepover_code_is_three_windows():
    """P1C = the P1 duty, then 22:00-22:30 and 06:30-07:00 on the premises."""
    window = naac.derive_window("P1C")
    assert len(window.segments) == 3
    assert window.segments[0] == {"start": "13:00", "end": "22:00"}
    assert window.paid_minutes == 9 * 60 + 3 * 60


@pytest.mark.parametrize("code", ["AL", "SL", "PH", "NO", "O", "CL-8", "1-6p", "/"])
def test_non_duty_codes_are_not_forced_through_the_grammar(code):
    """Leave codes and ad-hoc hour ranges are not shifts; returning None is how
    the loader knows to fall back to the sheet."""
    assert naac.derive_window(code) is None


# ── the home's own dictionary (2.3) ──────────────────────────────────────────
def test_the_dictionary_loads():
    codes = naac.load_shift_codes()
    assert len(codes) > 250, f"expected the full NAAC dictionary, got {len(codes)}"
    a7 = codes["A7"]
    assert a7.hours == 8
    assert a7.windows == (("07:00", "15:00"),)
    assert a7.is_working


def test_the_x_family_carries_the_49_hour_day():
    """8h10m is the frontline day since 2021-01-04, and the `x` codes are how the
    home writes it. 8.1667 rather than 8.1666 matters: over a 6-week cycle the
    difference is a visible number of minutes on a payslip."""
    codes = naac.load_shift_codes()
    for code in ("A7x", "A8x", "A9x", "A610x"):
        assert codes[code].hours == pytest.approx(8.1667, abs=1e-4), code


def test_leave_codes_are_present_in_both_hour_regimes():
    """AL is 8h for an office day and 8h10m for a frontline one, which is why the
    home writes two codes rather than one code and a lookup."""
    codes = naac.load_shift_codes()
    assert "AL" in codes and "ALx" in codes
    assert codes["ALx"].hours > codes["AL"].hours


# The five places the grammar and the sheet disagree, each understood:
#
#   A1230s  the sheet's Remarks say "1230a-9p", which is 00:30 to 21:00 - 20.5
#           hours against its own 時數 column of 8.5. The `a` is a slip.
#   F2      Remarks "1-8p" is 7 hours; the 時數 column says 6, and F is a 6-hour
#           code. Again the Remarks are the loose field.
#   K10     genuinely 22:00-08:00, but K7/K8/K9/K1230 are all ten-hour *day*
#   K10s    shifts starting at the hour they name. Nothing in the code says
#           which, so only the sheet can - and does.
#   N1030   a documented special: 8.5 hours, 22:30-07:00, the long or substitute
#           N. The grammar would give it the standard 9.
GRAMMAR_SHEET_DISAGREEMENTS = {"A1230s", "F2", "K10", "K10s", "N1030"}


def test_the_grammar_and_the_sheet_agree():
    """The cross-check the module exists to make possible."""
    disagreed = {}
    agreed = 0
    for code, spec in naac.load_shift_codes().items():
        derived = naac.derive_window(code)
        if derived is None or not spec.windows:
            continue
        sheet = (spec.windows[0][0], spec.windows[-1][1])
        if (derived.start, derived.end) == sheet:
            agreed += 1
        else:
            disagreed[code] = {"sheet": sheet, "grammar": (derived.start, derived.end)}

    assert agreed > 150, f"only {agreed} codes cross-checked; the parser has regressed"
    unexpected = set(disagreed) - GRAMMAR_SHEET_DISAGREEMENTS
    assert not unexpected, (
        "new grammar/sheet disagreements - either the sheet changed or the parser "
        f"broke: { {k: disagreed[k] for k in unexpected} }")
    resolved = GRAMMAR_SHEET_DISAGREEMENTS - set(disagreed)
    assert not resolved, (
        f"{sorted(resolved)} now agree; drop them from GRAMMAR_SHEET_DISAGREEMENTS "
        "so the list stays a true record of what is still odd")


def test_the_sheet_wins_where_they_disagree():
    """The loaded dictionary carries the sheet's hours, not the grammar's - it is
    what the home pays against."""
    codes = naac.load_shift_codes()
    assert codes["N1030"].hours == 8.5
    assert codes["N1030"].windows == (("22:30", "07:00"),)
    assert codes["K10"].windows == (("22:00", "08:00"),)


# ── escort locations (4.1) ───────────────────────────────────────────────────
def test_escort_locations_load_with_shared_codes_merged():
    """Two places share TMH and two share CPH in the home's own sheet. Both are
    kept as aliases rather than forcing the home to invent codes."""
    locations = naac.load_escort_locations()
    assert len(locations) == 18, f"expected 18 distinct codes, got {len(locations)}"
    assert len(locations["TMH"]["places"]) == 2
    assert len(locations["CPH"]["places"]) == 2
    assert locations["POH"]["name_en"] == "Pok Oi Hospital"


def test_codes_without_a_latin_abbreviation_survive():
    """Three places have no Latin short form in the source. Dropping them would
    silently lose three destinations."""
    codes = naac.escort_codes()
    assert {"深盲輔", "元盲輔", "盈愛"} <= codes


# ── task codes (4.1) ─────────────────────────────────────────────────────────
def test_task_codes_load():
    tasks = naac.load_task_codes()
    assert len(tasks) > 50
    assert tasks["#"].name_en == "Duty supervisor"
    assert tasks["e"].name_zh == "洗衣+搽葯"


def test_only_escort_tasks_require_a_location():
    """`needs_location` is what validation reads, so that a home can add its own
    escort task without an engine change."""
    needs = naac.location_required_task_codes()
    assert needs == {"f", "陪", "家"}, needs
    assert not naac.load_task_codes()["#"].needs_location


# ── facility config (2.2) ────────────────────────────────────────────────────
def test_the_dual_working_week_is_per_role():
    """44h and 49h run in the same building on the same roster, so the regime has
    to hang off the rank and not off the facility."""
    hours = facility_config.NAAC_WORKING_HOURS
    frontline = facility_config.working_hours_for_rank(hours, "PCW")
    office = facility_config.working_hours_for_rank(hours, "SW")
    therapist = facility_config.working_hours_for_rank(hours, "PT")

    assert frontline["weekly_hours"] == 49
    assert frontline["daily_hours"] == pytest.approx(8.1667, abs=1e-4)
    assert office["weekly_hours"] == 44 and office["daily_hours"] == 8.0
    assert therapist["weekly_hours"] == 44 and therapist["daily_hours"] == 9.0
    # Different rest-day entitlements per 6-week cycle, from the same document.
    assert office["rest_days_per_cycle"] == 9
    assert frontline["rest_days_per_cycle"] == 6


def test_an_unmapped_rank_returns_none_rather_than_guessing():
    """A wrong guess silently misprices every leave day for that person, and the
    cheaper guess (44h) is the likelier one - so the caller has to decide."""
    assert facility_config.working_hours_for_rank(
        facility_config.NAAC_WORKING_HOURS, "DRIVER") is None
    assert facility_config.working_hours_for_rank(
        facility_config.NAAC_WORKING_HOURS, None) is None


def test_the_duty_supervisor_marker_grants_no_authority():
    """The '#' is a rostering marker. If it ever implies approval rights it has
    to appear in the RBAC matrix instead, and it does not."""
    quota = facility_config.NAAC_DUTY_SUPERVISOR_QUOTA
    assert quota["grants_approval_rights"] is False
    assert quota["per_cycle_default"] == 12


def test_no_real_staff_names_are_committed_as_config():
    """Per-person quotas are employee data. The shape ships; the mapping does not.

    Cherry confirmed the handling on 1 Aug and added a requirement: the overrides
    must live in the database so an OWNER can change them without a deploy. So
    this asserts not just that the mapping is absent, but that the config points
    at where it actually lives - a config key holding an empty dict would drift
    back into being filled in.
    """
    quota = facility_config.NAAC_DUTY_SUPERVISOR_QUOTA
    assert "per_staff_overrides" not in quota
    assert quota["overrides_source"] == "staff_scheduling_constraints"


def test_no_config_value_anywhere_looks_like_a_person():
    """A blunt guard on the whole config block. The five names Cherry's document
    carried must not reappear in any key or value, however they get there."""
    import json

    blob = json.dumps(facility_config.NAAC_CONFIGS, ensure_ascii=False)
    for name in ("Pan Jianmin", "Jiang Ruting", "Qiu Huiyi", "Su Hua",
                 "Li Zhixiong", "潘建民", "姜汝廷", "邱惠儀", "蘇華", "李志雄"):
        assert name not in blob, f"{name} must not be committed as config"


def test_the_overnight_coverage_minimum_is_recorded():
    """Two staff between 18:00 and 07:00 is the reason the B130 / A2s / A220x
    codes exist at all."""
    windows = facility_config.NAAC_COVERAGE_MINIMUMS["windows"]
    overnight = next(w for w in windows if w["from"] == "18:00")
    assert overnight["min_staff"] == 2
    daytime = next(w for w in windows if w["from"] == "10:00")
    assert daytime["min_nurses"] == 1 and daytime["or_min_health_workers"] == 2


# ── sequencing rules (2.3) ───────────────────────────────────────────────────
def test_sequence_rules_are_off_by_default():
    """Homes A and B stated no adjacency rules, so they must get none - a default
    that fires would invent violations on their rosters."""
    assert DEFAULT_SEQUENCE_POLICY["max_consecutive_working_days"] == 0
    assert DEFAULT_SEQUENCE_POLICY["forbidden_before"] == []
    assert DEFAULT_SEQUENCE_POLICY["forbidden_after"] == []
    assert DEFAULT_SEQUENCE_POLICY["no_consecutive"] == []


def test_returned_naac_sheet_limits_new_shift_choices():
    active = naac.active_shift_codes()
    assert len(active) == 87
    assert {"A7", "A230", "A7N10", "NO", "O"} <= active
    assert "B830" not in active
    assert active <= set(naac.load_shift_codes())
    assert len(naac.load_shift_codes()) > len(active)


def test_confirmed_combined_night_code_requires_no_then_o():
    shifts, assignments = _roster((0, "A7N10"), (1, "NO"), (2, "O"))
    rule = {"id": "night", "rule_code": "night_chain", "active": True,
            "severity": "hard", "config_json": {
                "night_shift_types": ["A7N10"], "sleep_codes": ["NO"],
                "day_off_codes": ["O"]}}
    snapshot = replace(_naac_snapshot(shifts, assignments),
                       rule_definitions=(rule,))
    assert evaluate_night_rules(snapshot) == []
    working_no = replace(snapshot, shifts=(shifts[0], {**shifts[1], "is_working": True}, shifts[2]))
    assert _codes(evaluate_night_rules(working_no)) == ["night_chain"]
    snapshot = replace(snapshot, shifts=(shifts[0], shifts[2]),
                       assignments=(assignments[0], assignments[2]))
    assert [v["rule_code"] for v in evaluate_night_rules(snapshot)] == ["night_chain"]


def test_naac_retired_codes_remain_readable_but_unavailable_for_assignment(monkeypatch):
    class Query:
        def __init__(self, rows):
            self.data = rows

        def select(self, *_args): return self
        def eq(self, key, value):
            self.data = [row for row in self.data if row[key] == value]
            return self
        def order(self, *_args, **_kwargs): return self
        def limit(self, count):
            self.data = self.data[:count]
            return self
        def execute(self): return self

    class Client:
        def __init__(self, facility=True):
            self.facility = facility

        def table(self, name):
            if name == "facilities":
                return Query([{"id": "naac", "code": "NAAC"}] if self.facility else [])
            return Query([
                {"id": "one", "org_id": "org", "shift_type": "A7"},
                {"id": "two", "org_id": "org", "shift_type": "B830"},
            ])

    monkeypatch.setattr(roster, "org_id_for", lambda *_args: "org")
    definitions = roster.get_shift_defs(Client(), "naac")
    assert [row.shift_type for row in definitions] == ["A7", "B830"]
    assert [row.shift_type for row in definitions if row.available_for_assignment] == ["A7"]
    with pytest.raises(ValueError, match="facility not found"):
        roster.get_shift_defs(Client(facility=False), "naac")


@pytest.mark.parametrize(("codes", "patterns", "expected"), [
    ({"A230", "A7"},    ["A230*"],  {"A230"}),
    ({"A230E", "A7"},   ["A230*"],  {"A230E"}),   # prefix catches the task marker
    ({"A230E", "A7E"},  ["*E"],     {"A230E", "A7E"}),  # suffix catches the position
    ({"P1", "P2", "A7"}, ["P*"],    {"P1", "P2"}),
    ({"A7", "A9"},      ["A7"],     {"A7"}),      # bare pattern is exact
    ({"A70"},           ["A7"],     set()),
])
def test_pattern_matching_selects_the_right_codes(codes, patterns, expected):
    """NAAC writes the task marker into the duty code, so `A230e` has to be
    reachable as an A230 shift and as an E position, depending on the rule."""
    assert _matches_any(codes, patterns) == expected


def _codes(violations) -> list[str]:
    return sorted(v["rule_code"] for v in violations)


def test_a_p_shift_the_day_before_an_an_shift_is_caught():
    shifts, assignments = _roster((0, "P2"), (1, "AN"))
    violations = evaluate_sequence_rules(_naac_snapshot(shifts, assignments))
    assert _codes(violations) == ["shift_sequence"]
    assert violations[0]["details"]["relation"] == "before"
    assert violations[0]["details"]["previous_day"] == ["P2"]
    # Reported on the AN day, which is the one that has to move.
    assert violations[0]["date"] == _day(1)


def test_an_a_shift_the_day_before_an_an_shift_is_allowed():
    """The home's stated preference is A7, A1030 or A9 before an AN."""
    shifts, assignments = _roster((0, "A7"), (1, "AN"))
    assert evaluate_sequence_rules(_naac_snapshot(shifts, assignments)) == []


def test_a7_after_a230_e_duty_is_caught():
    shifts, assignments = _roster((0, "A230"), (1, "A7"))
    tasks = ({"shift_assignment_id": "assign-0", "task_id": "e-def",
              "task_label": "Laundry and ointment"},)
    definitions = ({"id": "e-def", "task_code": "e"},)
    violations = evaluate_sequence_rules(_naac_snapshot(
        shifts, assignments, tasks=tasks, task_definitions=definitions))
    assert _codes(violations) == ["shift_sequence"]
    assert violations[0]["details"]["relation"] == "after"


def test_plain_a230_does_not_imply_e_duty():
    shifts, assignments = _roster((0, "A230"), (1, "A7"))
    assert evaluate_sequence_rules(_naac_snapshot(shifts, assignments)) == []


def test_legacy_planner_e_task_is_checked_without_database_writes():
    shifts, assignments = _roster((0, "A230"), (1, "A7"))
    assignments[0]["tasks"] = ["e"]
    violations = evaluate_sequence_rules(_naac_snapshot(shifts, assignments))
    assert _codes(violations) == ["shift_sequence"]


def test_retired_shift_cannot_be_assigned_through_api(monkeypatch):
    from types import SimpleNamespace
    from fastapi import HTTPException
    from api.routers import roster as router
    from emma_core.models import ShiftDef

    monkeypatch.setattr(router.svc, "get_shift_defs", lambda *_: [
        ShiftDef(id="retired", shift_type="B830", available_for_assignment=False)])
    with pytest.raises(HTTPException) as error:
        router._upsert_cell(SimpleNamespace(shift_type="B830"),
                            SimpleNamespace(client=None, facility_id="naac", role="OWNER"), action="create")
    assert error.value.status_code == 422


def test_kitchen_duty_on_consecutive_days_is_caught():
    shifts, assignments = _roster((0, "A130"), (1, "A230"))
    tasks = ({"shift_assignment_id": "assign-0", "task_label": "廚"},
             {"shift_assignment_id": "assign-1", "task_label": "e"})
    violations = evaluate_sequence_rules(_naac_snapshot(shifts, assignments, tasks=tasks))
    assert _codes(violations) == ["shift_sequence"]
    assert violations[0]["details"]["relation"] == "no_consecutive_tasks"


def test_kitchen_duty_with_a_day_between_is_allowed():
    shifts, assignments = _roster((0, "A130"), (2, "A230"))
    tasks = ({"shift_assignment_id": "assign-0", "task_label": "廚"},
             {"shift_assignment_id": "assign-1", "task_label": "e"})
    assert evaluate_sequence_rules(_naac_snapshot(shifts, assignments, tasks=tasks)) == []


def test_kitchen_rule_does_not_treat_morning_e_as_a230_e():
    shifts, assignments = _roster((0, "A7"), (1, "A130"))
    tasks = ({"shift_assignment_id": "assign-0", "task_label": "e"},
             {"shift_assignment_id": "assign-1", "task_label": "廚"})
    assert evaluate_sequence_rules(_naac_snapshot(shifts, assignments, tasks=tasks)) == []


def test_eight_consecutive_days_is_allowed_and_nine_is_not():
    eight = _roster(*[(d, "A7") for d in range(8)])
    assert evaluate_sequence_rules(_naac_snapshot(*eight)) == []

    nine = _roster(*[(d, "A7") for d in range(9)])
    violations = evaluate_sequence_rules(_naac_snapshot(*nine))
    assert _codes(violations) == ["max_consecutive_days"]
    assert violations[0]["details"]["run_length_at_breach"] == 9


def test_a_long_run_is_reported_once_not_once_per_day():
    """A 12-day run is one scheduling mistake. Four near-identical rows would
    bury everything else in the same validation report."""
    twelve = _roster(*[(d, "A7") for d in range(12)])
    violations = evaluate_sequence_rules(_naac_snapshot(*twelve))
    assert len(violations) == 1
    assert violations[0]["details"]["run_length_at_breach"] == 9


def test_a_rest_day_restarts_the_run():
    """Days 0-5 then 7-12: two runs of six, neither over the limit."""
    split = _roster(*[(d, "A7") for d in list(range(6)) + list(range(7, 13))])
    assert evaluate_sequence_rules(_naac_snapshot(*split)) == []


def test_homes_without_a_sequence_rule_get_no_violations():
    """Home B rosters 12-hour blocks back to back by design. With no rule row the
    evaluator must return immediately rather than apply someone else's practice."""
    shifts, assignments = _roster(*[(d, "7A") for d in range(20)])
    snapshot = RosterSnapshot(
        facility_id="facility-b", roster_version_id="v", period_id="p",
        period_start=date(2026, 8, 1), period_end=date(2026, 9, 11),
        facility={"id": "facility-b", "code": "B"},
        staff=({"id": "staff-1", "rank": "PCW", "employment_type": "local_ft"},),
        shifts=tuple(shifts), assignments=tuple(assignments),
    )
    assert evaluate_sequence_rules(snapshot) == []


@pytest.mark.parametrize("first,second,rank", [
    ("A230#", "A7#", "SW"),
    ("P2", "A7N10", "WA"), ("P2", "G7N10", "WA"),
    ("A1", "A7N10", "WA"), ("A1", "G7N10", "WA"),
    ("A230", "A130", "WA"), ("A130", "A230", "WA"),
])
def test_confirmed_pairs_are_hard_and_facility_scoped(first, second, rank):
    snap = _naac_snapshot(*_roster((0, first), (1, second)))
    snap = replace(snap, staff=({**snap.staff[0], "rank": rank},))
    findings = evaluate_sequence_rules(snap)
    assert [row["severity"] for row in findings] == ["hard"]
    soft = replace(snap, rule_definitions=({**snap.rule_definitions[0], "severity": "soft"},))
    assert [row["severity"] for row in evaluate_sequence_rules(soft)] == ["hard"]
    assert not evaluate_sequence_rules(replace(snap, facility={"code": "SA"}, rule_definitions=()))
    if {first, second} == {"A130", "A230"}:
        assert not evaluate_sequence_rules(replace(snap, staff=({**snap.staff[0], "rank": "PCW"},)))


def test_sequence_edges_and_recovery_cross_cycle_with_no_invented_no_to_o_rule():
    snap = _naac_snapshot(*_roster((0, "G7N10"), (1, "NO"), (2, "O")))
    edge = dict(snap.shifts[0], date=_day(-1), shift_type="A1", id="prior", staff_id="staff-1")
    snap = replace(snap, period_start=date.fromisoformat(_day(0)), adjacent_cells=(edge,))
    assert len(evaluate_sequence_rules(snap)) == 1
    assert not evaluate_night_rules(snap)
    following = replace(snap, period_start=date.fromisoformat(_day(1)),
                        shifts=(snap.shifts[1],), assignments=(snap.assignments[1],),
                        adjacent_cells=({**edge, "date": _day(0), "shift_type": "G7N10"},))
    finding, = evaluate_night_rules(following)
    assert finding["details"]["missing"][0]["required"] == ["O"]
    assert finding["shift_id"] is None
    assert not evaluate_night_rules(replace(following, adjacent_cells=()))


def test_staffing_counts_unique_people_checks_handover_and_blocks_evening_shortfall():
    shifts, assignments = _roster(*[(0, code) for code in
        ("A7#", "A230#", "A7", "P2", "A7", "A7", "A7", "A7", "A7", "P2", "A1")])
    shifts[3].update(start_time="15:00", end_time="22:00")
    ranks = ["WW", "PW", "EN", "EN", "WA", "WA", "WA", "WW", "PW", "SW", "WW"]
    staff = [{"id": str(i), "rank": rank} for i, rank in enumerate(ranks)]
    for assignment, person in zip(assignments, staff):
        assignment["staff_id"] = person["id"]
    day = date.fromisoformat(_day(0))
    snap = replace(_naac_snapshot(shifts, assignments), staff=tuple(staff),
                   period_start=day, period_end=day)
    hard, advisory = evaluate_naac_staffing(snap)
    assert hard["severity"] == "hard" and "WA P2 0/4" in hard["message"]
    assert advisory["severity"] == "soft" and "WA P2" not in advisory["message"]
    shifts[3]["start_time"] = "15:01"
    assignments[6]["staff_id"] = assignments[5]["staff_id"]
    hard, _ = evaluate_naac_staffing(snap)
    assert hard["severity"] == "hard"
    assert hard["details"]["gaps_minutes"] == [[900, 901]]
    assert "WA A7 2/3" in hard["message"]
    assert not evaluate_naac_staffing(replace(snap, facility={"code": "B"}))


def test_a_night_needs_two_people_through_to_the_morning():
    def gaps(*nights):
        shifts, assignments = _roster((0, "A230"), *((0, code) for code, _, _ in nights))
        for shift, (start, end) in zip(shifts, [("14:30", "22:30"), *(clock[1:] for clock in nights)]):
            shift.update(start_time=start, end_time=end, cross_midnight=end < start)
        staff = [{"id": str(i), "rank": "WA"} for i in range(len(assignments))]
        for assignment, person in zip(assignments, staff):
            assignment["staff_id"] = person["id"]
        day = date.fromisoformat(_day(0))
        snap = replace(_naac_snapshot(shifts, assignments), staff=tuple(staff),
                       period_start=day, period_end=day)
        finding = evaluate_naac_staffing(snap)[0]
        assert finding["severity"] == "hard"
        return finding["details"]["night_gaps_minutes"]

    early, late = ("N10", "22:00", "07:00"), ("N1015", "22:15", "07:15")
    # Before ten the evening has one person here, so that part always shows.
    assert gaps(early, late) == [[1080, 1320]]
    assert gaps(early) == [[1080, 1320], [1350, 1860]]


def test_missing_recovery_in_published_neighbour_and_anonymous_cover_block_publish():
    for code in ("A7#", "A230#", "A7N10", "G7N10"):
        shifts, assignments = _roster((0, code))
        snap = replace(_naac_snapshot(shifts, assignments), period_end=date.fromisoformat(_day(0)))
        assert not evaluate_night_rules(snap)
        published = replace(snap, has_next_published=True)
        issue, = evaluate_night_rules(published)
        assert issue["severity"] == "hard"
        assert issue["details"]["missing"][0]["offset_days"] == 1
        assignments[0].update(staff_id=None, is_agency=True)
        assert _codes(evaluate_night_rules(snap)) == ["recovery_staff_required"]


def test_naac_review_carries_rest_days_without_assuming_a_future_roster():
    from emma_core.models import ValidationOut
    from emma_core.services.validation import validate_snapshot

    shifts, assignments = _roster((39, "G7N10"), (38, "A7#"))
    assignments[1]["status"] = "cancelled"
    snap = _naac_snapshot(shifts, assignments)
    result = ValidationOut.model_validate(validate_snapshot(snap))
    assert result.naac_review.model_dump() == {
        "ratio_configured": False, "floor_configured": False,
        "period_days": 42, "ratio_days": 0, "floor_days": 0, "recovery_count": 2,
    }
    assert [(r.date.isoformat(), r.staff_id, r.shift_type) for r in result.pending_recovery] == [
        (_day(40), "staff-1", "NO"), (_day(41), "staff-1", "O"),
    ]
    shifts[0]["shift_type"] = "A7#"
    assert validate_snapshot(snap)["pending_recovery"] == [
        {"staff_id": "staff-1", "date": _day(40), "shift_type": "O"},
    ]
    published = validate_snapshot(replace(snap, has_next_published=True))
    assert not published["pending_recovery"]
    assert "supervisor_day_off" in _codes(published["violations"])
    assert "naac_review" not in validate_snapshot(replace(snap, facility={"code": "B"}))


def test_floor_review_only_counts_dates_that_were_evaluated():
    from emma_core.services.validation import validate_snapshot

    snap = _naac_snapshot(*_roster((0, "A7"), (1, "O")))
    rule = dict(unit_id="1F", time_window_start="09:00", time_window_end="10:00",
                min_count=1, condition_json={"weekdays": [0]})
    for end, count in [(_day(-1), 0), (_day(1), 1)]:
        dated = replace(snap, floor_min_staffing_rules=(dict(rule, effective_to=end),))
        assert validate_snapshot(dated)["naac_review"]["floor_days"] == count


def test_ratio_days_require_matching_counts_but_allow_recorded_zero():
    from emma_core.services.validation import _naac_ratio_days

    rule = {"id": "rn", "unit_id": "1F", "care_level": "high", "ratio_residents_per_staff": 12}
    snap = replace(_naac_snapshot([], []), ratio_rules=(rule,))
    rows = [{"date": _day(i), "rule_id": "rn"} for i in (0, 0, 1)]
    counts = {"date": _day(0), "unit_id": "1F", "care_level": "high", "resident_count": 0}
    assert _naac_ratio_days(snap, rows) == 0
    assert _naac_ratio_days(replace(snap, resident_counts=(dict(counts, unit_id="2F"),)), rows) == 0
    assert _naac_ratio_days(replace(snap, resident_counts=(counts,)), rows) == 1


def test_literal_rank_permissions_and_long_nights():
    from emma_core import naac_rules
    from emma_core.constants import Rank
    from emma_core.services.validation import evaluate_core_constraints

    assert set(naac_rules.RANKS) <= naac.active_shift_codes()
    assert set().union(*naac_rules.RANKS.values()) <= set(Rank)
    assert naac_rules.RANKS["N1015"] == {"WW", "WA"}
    assert naac_rules.RANKS["K10"] == {"WA"}
    snap = _naac_snapshot(*_roster((0, "A230")))
    assert "assignment_eligibility" in _codes(evaluate_core_constraints(snap))
    wa = replace(snap, staff=({**snap.staff[0], "rank": "WA"},),
                 assignments=({**snap.assignments[0], "role": "WA"},))
    assert "assignment_eligibility" not in _codes(evaluate_core_constraints(wa))


def test_evening_counts_one_explicit_e_without_counting_a_person_twice():
    shifts, assignments = _roster((0, "P2"), (0, "P2"), (0, "P2"), (0, "A230"))
    staff = []
    for i, assignment in enumerate(assignments):
        assignment.update(staff_id=str(i), role="WA")
        staff.append({"id": str(i), "rank": "WA"})
    day = date.fromisoformat(_day(0))
    snap = replace(_naac_snapshot(shifts, assignments), staff=tuple(staff),
                   period_start=day, period_end=day)

    def shortfall(snapshot):
        return [s for s in evaluate_naac_staffing(snapshot)[0]["details"]["shortfalls"]
                if s.startswith("WA P2")]

    assert "3/4" in shortfall(snap)[0]
    assignments[0]["tasks"] = ["e"]
    assert "3/4" in shortfall(snap)[0]
    assignments[0]["tasks"] = []
    task = {"shift_assignment_id": "assign-3", "task_id": "def", "task_label": "Laundry"}
    linked = replace(snap, task_assignments=(task,), task_definitions=({"id": "def", "task_code": "e"},))
    assert not shortfall(linked)
    task["suspended_by_leave"] = True
    assert "3/4" in shortfall(linked)[0]
    assignments[3]["tasks"] = ["e"]
    assert not shortfall(snap)
    assignments[3]["staff_id"] = "0"
    assert "3/4" in shortfall(snap)[0]


def test_reviewed_task_codes_are_literal_and_exclude_unconfirmed_answers():
    from scripts.import_naac_tasks import PENDING, task_row
    assert PENDING == {"IP", "巡", "頌", "參"}
    assert task_row("IP", "", "", "待確認", "") is None
    assert task_row("ip", "個別訓練", "", "正確", "")["task_name"] == "ip"
    assert task_row("CP", "", "", "已停用", "") is None
    assert task_row("cp", "", "", "正確", "cp到訪服務")["task_name"] == "cp"
    family = task_row("家", "old", "14:00", "需更正", "家屬會")
    assert family["task_name_zh"] == "家屬會" and not family["needs_location"]
    assert not family["description"]
    assert task_row("飯", "", "", "需更正", "")["task_category"] == "naac:care"
    assert task_row("*9", "", "", "正確", "對晚上9點藥")["requires_audit"]
    assert task_row("©1", "", "", "需更正", "")["task_name_zh"] == "♥1"
