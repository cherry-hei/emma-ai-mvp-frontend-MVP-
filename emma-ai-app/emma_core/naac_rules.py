"""Shared TAHDuty rules from NAAC's December 2026 response."""

from datetime import timedelta

VERSION = "2026-12-task-sheet-v2"
AN = frozenset({"AN", "A7N10", "G7N10", "A7N1015", "G7N1015", "G7XN1015"})
RECOVERY = ("NO", "O")
MAX_RUN = 8
WA_P2_MINIMUM = 4
NURSING_WINDOW = (600, 960)
# The end runs past midnight.
NIGHT_WINDOW = (1080, 1860)
NIGHT_MINIMUM = 2
NIGHT_POST = ("N10", "WA")
ROOM_TASKS = frozenset(f"執{i}" for i in range(1, 16))
NURSING = frozenset({"RN", "EN", "HW"})
# Literal rank lists from column R. Keep hour-based leave
# out of this lookup. Never infer that two different ranks are interchangeable.
OFFICERS = frozenset({"SW", "WW", "PW"})
GENERAL = frozenset({"UIC", "SW", "EN", "HW", "WW", "PW", "WA", "WM"})
FRONTLINE = frozenset({"WA", "WM", "COOK", "PCW"})
RANKS = {
    **dict.fromkeys(("P2", "A1", "B7", "G7", "A7s", "G2", "B9", "A9s", "A8", "B7s", "G7s"), GENERAL),
    **dict.fromkeys(("A7#", "A230#", "B7#"), OFFICERS),
    **dict.fromkeys(("A9x", "A8x"), {"WA", "PCW", "WM"}),
    **dict.fromkeys(("A230", "A1030", "A7N10", "G7N10", "N10", "G7N1015",
                     "A7N1015", "G7x", "G7xN1015", "N10s"), {"WA"}),
    **dict.fromkeys(("A610", "G130", "K830", "A610s", "A610x", "A130x", "G610s"), {"COOK"}),
    **dict.fromkeys(("ALx", "FFLx", "SLx", "BDLx", "FUNLx", "IACLx", "MARLx",
                     "MLx", "NPLx", "NPSLx", "PLx"), FRONTLINE),
    "A130": {"WA", "COOK"},
    "NO": {"WW", "WA"},
    "N1015": {"WW", "WA"},
    "K10": {"WA"},
    "K10s": {"WA"},
    "B930": {"WA", "PCW", "COOK"},
    "P1": {"UIC", "SW", "WW", "PW", "WA", "WM"},
    "A7x": {"WA", "PCW"},
    "A11x": {"PCW"},
}
MINIMUMS = (
    ("A7#", {"A7#"}, OFFICERS, 1),
    ("A230#", {"A230#"}, OFFICERS, 1),
    ("Nursing A7", {"A7"}, NURSING, 1),
    ("Nursing A130/P2", {"A130", "P2"}, NURSING, 1),
    ("WA A7", {"A7"}, {"WA"}, 3),
)


def daily_minimums(day, holiday):
    yield from MINIMUMS
    if day.weekday() < 5 and not holiday:
        yield "Officer team A7", {"A7"}, OFFICERS, 2
        yield "Officer team P2/A1", {"P2", "A1"}, OFFICERS, 2
        yield "Social worker P", {"P2", "A1"}, {"SW"}, 1
    else:
        yield "Officer team A7", {"A7"}, OFFICERS, 1
        yield "Officer team P1/A1", {"P1", "A1"}, OFFICERS, 1
    if day.weekday() == 6:
        yield "Sunday kitchen WA", {"A130"}, {"WA"}, 1


def conditional_duties(day):
    """Count distinct people first. The single-cook pattern replaces the normal one."""
    yield "COOK", 1, "Single cook B930/K830", {"B930", "K830"}, {"COOK"}
    if day.weekday() != 6:
        yield "COOK", 1, "Single cook WA A130", {"A130"}, {"WA"}
    if day.weekday() < 5:
        for code in ("A610", "A130"):
            yield "COOK", 2, f"Cook {code}", {code}, {"COOK"}
    for code in ("A8", "P2"):
        yield "WM", 2, f"WM {code}", {code}, {"WM"}


def duty_windows(duties, window):
    """Partition a window at each handover, preserving split breaks."""
    segments = []
    first, last = window
    edges = {first, last}
    for key, windows in duties:
        for start, end, overnight in windows:
            lo, hi = max(first, start), min(last, end + 1440 if overnight else end)
            if lo < hi:
                edges.update((lo, hi))
                segments.append((lo, hi, key))
    times = sorted(edges)
    for lo, hi in zip(times, times[1:]):
        yield lo, hi, {key for start, end, key in segments if start <= lo and end >= hi}


def nursing_gaps(duties):
    """Minutes without one nurse or two health workers between 10:00 and 16:00."""
    return [[lo, hi] for lo, hi, present in duty_windows(duties, NURSING_WINDOW)
            if len(present) < 2 and not any(rank in {"RN", "EN"} for _, rank in present)]


def night_gaps(duties):
    """Overnight minutes with too few people on duty."""
    return [[lo, hi] for lo, hi, present in duty_windows(duties, NIGHT_WINDOW)
            if len(present) < NIGHT_MINIMUM]


def forbidden_pairs(rank: str) -> set[tuple[str, str]]:
    # Rows 32 to 38. Only the last two are restricted to assistants.
    pairs = {("A230#", "A7#")}
    pairs.update((before, after) for before in ("A1", "P2")
                 for after in ("A7N10", "G7N10"))
    if rank == "WA":
        pairs.update({("A230", "A130"), ("A130", "A230")})
    return pairs


def recovery_days(day, code):
    if code.endswith("#"):
        # Separate MVP day-off requirement, independent of the pair survey.
        yield day + timedelta(days=1), "O"
    elif code in AN:
        for offset, required in enumerate(RECOVERY, 1):
            yield day + timedelta(days=offset), required
