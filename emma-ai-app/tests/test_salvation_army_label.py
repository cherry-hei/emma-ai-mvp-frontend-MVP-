"""救世軍 label: seed/code/UI use 救世軍 directly, never 救世軍式.

Also covers the pure helpers of the DB rename script and the synthetic
seed script (both dry-run by default; live DB runs are not tested here).
"""
from __future__ import annotations

import importlib.util
import pathlib
from datetime import date

REPO = pathlib.Path(__file__).resolve().parents[2]
APP = REPO / "emma-ai-app"


def _load_script(name):
    spec = importlib.util.spec_from_file_location(
        name, APP / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_no_salvation_army_style_label_anywhere():
    offenders = []
    for root in (APP / "emma_core", APP / "scripts", REPO / "src", REPO / "docs"):
        for path in root.rglob("*"):
            if path.is_file() and path.suffix in {".py", ".ts", ".tsx", ".md"}:
                if "救世軍式" in path.read_text(encoding="utf-8", errors="ignore"):
                    offenders.append(str(path.relative_to(REPO)))
    assert offenders == []


def test_seed_and_vocab_name_facility_salvation_army():
    from emma_core.importers.vocab import HOME_A

    assert HOME_A.name == "救世軍"
    seed = (APP / "scripts" / "seed.py").read_text(encoding="utf-8")
    assert '"code": "A", "name": "救世軍"' in seed
    assert 'org("ORG_A", "救世軍")' in seed


def test_rename_script_plan_only_touches_stale_names():
    module = _load_script("rename_salvation_army")
    plan = module.plan_renames({
        "facilities": [{"id": "f1", "name": "Care Home A (救世軍式)"}],
        "organisations": [{"id": "o1", "name": "救世軍"}],
    })
    assert plan == [("facilities", "f1", "Care Home A (救世軍式)")]


def test_synthetic_seed_plan_is_labelled_and_covers_demand():
    module = _load_script("seed_synthetic_facility")
    rows = module.synthetic_staff_rows("f1")
    assert rows and all(r["name"].startswith("SYN-") for r in rows)
    staff_by_rank: dict[str, list[str]] = {}
    for i, row in enumerate(rows):
        staff_by_rank.setdefault(row["rank"], []).append(f"s{i}")
    plan = module.demand_plan(date(2027, 1, 4), staff_by_rank)
    assert len(plan) == module.PERIOD_DAYS * sum(
        head for _, _, head in module.DAILY_DEMAND)
    assert all(item["staff_id"] for item in plan)
    # Nobody is assigned twice on the same day in the source baseline.
    seen = [(item["staff_id"], item["date"]) for item in plan]
    assert len(seen) == len(set(seen))
