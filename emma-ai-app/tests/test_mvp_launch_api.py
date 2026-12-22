"""Roster completeness and access checks for the trial."""

from datetime import date
from types import SimpleNamespace

import pytest

from api.deps import AuthCtx, get_ctx
from api.main import app
from api.routers import roster
from emma_core.errors import RosterReadConflict
from emma_core.services._common import version_rows
from emma_core.models import Profile
from emma_core.services import ai_compliance, ai_gateway, audit, me, optimize
from fastapi.testclient import TestClient
from tests.test_optimize_service import FakeSupabase, build_store


def test_staff_cannot_query_compliance_suggestions_or_download_exports():
    ctx = AuthCtx(
        token="synthetic",
        client=None,
        profile=Profile(
            id="synthetic-profile", role="staff", facility_id="synthetic-facility"
        ),
    )
    original = dict(app.dependency_overrides)
    app.dependency_overrides[get_ctx] = lambda: ctx
    try:
        with TestClient(app) as client:
            assert client.get("/audit-logs").status_code == 403
            assert client.get("/rosters/test").status_code == 403
            assert client.get("/roster-versions").status_code == 403
            assert client.post("/validate-roster", json={"roster_version_id": "test"}).status_code == 403
            assert (
                client.post(
                    "/ai/compliance-qa", json={"question": "staffing ratio"}
                ).status_code
                == 403
            )
            assert (
                client.get("/exports/naac/tahduty.xlsx?period_id=synthetic").status_code
                == 403
            )
            assert (
                client.get("/sl-incidents/synthetic/ai-suggestion").status_code == 403
            )
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(original)


def test_a_manager_cannot_enable_external_ai_for_an_unlisted_tenant(monkeypatch):
    monkeypatch.setattr(ai_gateway.settings, "bedrock_enabled", True)
    monkeypatch.setattr(ai_gateway.settings, "ai_synthetic_facility_ids", "approved-synthetic")
    monkeypatch.setattr(ai_gateway.BedrockProvider, "complete", lambda *a, **k: pytest.fail("External AI must stay off"))
    monkeypatch.setitem(ai_compliance.CHECKS, "staffing_ratio", lambda *a: (
        "compliant", {"date": "2026-11-03", "passing": 1, "total": 1, "checks": [], "failing": []}
    ))
    monkeypatch.setattr(audit, "record", lambda *a, **k: None)
    ctx = AuthCtx(token="synthetic", client=None,
                  profile=Profile(id="manager", role="OWNER", facility_id="unlisted-tenant"))
    original = dict(app.dependency_overrides)
    app.dependency_overrides[get_ctx] = lambda: ctx
    try:
        with TestClient(app) as client:
            status = client.get("/ai/status").json()
            assert status["providers"] == ["offline"]
            assert not status["bedrock_enabled"]
            response = client.post("/ai/compliance-qa", json={
                "question": "staffing ratio", "date": "2026-11-03", "roster_version_id": "draft-a",
                "facility_id": "approved-synthetic",
            })
            assert response.status_code == 200
            assert response.json()["verdict"] == "compliant"
            assert not response.json()["explained"]
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(original)


def test_only_published_neighbours_are_bound_to_the_naac_review():
    from datetime import date
    from emma_core.services.validation import adjacent_naac_cells

    db = FakeSupabase()
    db.data["roster_periods"] = [
        dict(id="before", facility_id="f", period_end="2026-12-20"),
        dict(id="after", facility_id="f", period_start="2027-02-01"),
    ]
    db.data["roster_versions"] = [
        dict(id="a", facility_id="f", period_id="before", status="published", content_updated_at="first"),
        dict(id="b", facility_id="f", period_id="after", status="draft", content_updated_at="second"),
    ]
    start, end = date(2026, 12, 21), date(2027, 1, 31)
    revisions = []
    assert adjacent_naac_cells(db, "f", start, end, revisions=revisions) == ((), False)
    assert revisions == [{"id": "a", "revision": "first"}]
    db.data["roster_versions"][1]["status"] = "published"
    revisions = []
    assert adjacent_naac_cells(db, "f", start, end, revisions=revisions) == ((), True)
    assert revisions[-1] == {"id": "b", "revision": "second"}


def test_large_roster_is_complete_and_scoped(monkeypatch):
    db = FakeSupabase()
    db.data["roster_versions"] = [dict(id="v", facility_id="f", content_updated_at="initial")]
    cells = [{"id": i, "facility_id": "f", "roster_version_id": "v"} for i in range(43 * 42)]
    db.data["shifts"] = list(reversed(cells)) + [
        dict(cells[0], facility_id="other"), dict(cells[0], roster_version_id="draft"),
    ]
    assert version_rows(db, "f", "v") == cells

    query = type(db.table("shifts"))
    execute = query.execute

    def edit_first_page(self):
        result = execute(self)
        if self._t == "shifts" and result.data[0]["id"] >= 500:
            db.data["roster_versions"][0]["content_updated_at"] = "changed"
        return result

    monkeypatch.setattr(query, "execute", edit_first_page)
    with pytest.raises(RosterReadConflict, match="changed"):
        version_rows(db, "f", "v")

    def drop_tail(self):
        result = execute(self)
        if self._t == "shifts" and result.data[0]["id"] >= 500:
            result.data = []
        return result

    monkeypatch.setattr(query, "execute", drop_tail)
    with pytest.raises(RosterReadConflict, match="Incomplete"):
        version_rows(db, "f", "v")


def test_staff_week_uses_each_cycles_operative_version():
    db = FakeSupabase()
    db.data["staff"] = [dict(id="nurse", facility_id="f")]
    db.data["roster_periods"] = [
        dict(id="p1", facility_id="f", period_start="2026-12-01", period_end="2026-12-31"),
        dict(id="p2", facility_id="f", period_start="2027-01-01", period_end="2027-01-31"),
    ]
    db.data["roster_versions"] = [
        dict(id="old", facility_id="f", period_id="p1", status="published", created_at=1),
        dict(id="draft", facility_id="f", period_id="p1", version_type="manual", created_at=2),
        dict(id="new", facility_id="f", period_id="p2", version_type="manual", created_at=3),
    ]
    db.data["shifts"] = [
        dict(id=v, facility_id="f", roster_version_id=v, date=d, shift_type=code, is_working=True)
        for v, d, code in [("old", "2026-12-31", "A7"), ("draft", "2026-12-31", "A9"),
                           ("new", "2027-01-01", "P2")]
    ]
    db.data["shift_assignments"] = [
        dict(id=v, shift_id=v, staff_id="nurse") for v in ("old", "draft", "new")
    ]

    def read():
        return me.my_roster(db, "f", "nurse", start=date(2026, 12, 31), end=date(2027, 1, 1))

    assert [day["shift_type"] for day in read()["days"]] == ["A7", "P2"]
    db.data["roster_periods"][1]["period_start"] = "2026-12-31"
    assert [day["shift_type"] for day in read()["days"]] == ["A7", "P2"]
    assert me.colleagues_on(db, "f", date(2027, 1, 1)) == []
    db.data["shifts"].append(dict(db.data["shifts"][-1], id="overlap", date="2026-12-31"))
    assert read()["days"][0]["shift_type"] == "A7"
    db.data["roster_versions"][-1]["status"] = "published"
    with pytest.raises(RosterReadConflict, match="Overlapping"):
        read()


def test_staff_request_choices_skip_retired_codes(monkeypatch):
    active = SimpleNamespace(available_for_assignment=True)
    retired = SimpleNamespace(available_for_assignment=False)
    monkeypatch.setattr(roster.svc, "get_shift_defs", lambda *_: [active, retired])

    def choices(role):
        ctx = AuthCtx(token="synthetic", client=None, profile=Profile(id="a", role=role, facility_id="f"))
        return roster.shift_definitions(ctx)

    assert choices("staff") == [active]
    assert choices("OWNER") == [active, retired]


def test_solver_rejects_assignment_swap_between_chunks(monkeypatch):
    db = build_store()
    version = db.data["roster_versions"][0]
    version["content_updated_at"] = "first"
    shifts = db.data["shifts"]
    assignments = db.data["shift_assignments"]
    for i in range(495):
        shift = dict(shifts[1], id=f"slot-{i:03}")
        shifts.append(shift)
        assignments.append(dict(assignments[1], id=f"assignment-{i}", shift_id=shift["id"]))
    assignments[-1]["staff_id"] = "cw2"
    query = type(db.table("shift_assignments"))
    execute = query.execute

    def swap_after_read(self):
        page = execute(self)
        if self._t == "shift_assignments" and version["content_updated_at"] == "first":
            assignments[1] = dict(assignments[1], staff_id="cw2")
            assignments[-1] = dict(assignments[-1], staff_id="cw1")
            version["content_updated_at"] = "second"
        return page

    monkeypatch.setattr(query, "execute", swap_after_read)
    with pytest.raises(RosterReadConflict, match="Roster changed"):
        optimize.load_inputs(db, "f1", "p1")


def test_staff_audit_insert_needs_no_history_read_access():
    calls = []

    def insert(row, **options):
        calls.append(options)
        return SimpleNamespace(execute=lambda: SimpleNamespace(data=[], count=1))

    writer = SimpleNamespace(table=lambda _: SimpleNamespace(insert=insert))
    result = audit.record(writer, facility_id="f", action="update", entity_table="staff")
    assert result["action"] == "update"
    assert calls == [{"returning": "minimal", "count": "exact"}]
