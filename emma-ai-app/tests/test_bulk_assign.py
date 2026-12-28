"""Bulk rostering: service semantics + HTTP contract (offline fake DB)."""
from __future__ import annotations

from datetime import date

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from api.deps import AuthCtx, get_ctx
from api.main import app
from api.routers import roster as roster_router
from emma_core.models import BulkAssignRequest, Profile, ShiftDef
from emma_core.services import roster as roster_svc

START = date(2027, 1, 4)  # Monday
SHIFT_DEF = ShiftDef(id="sd-a", shift_type="A", start_time="07:00",
                     end_time="15:00", is_working=True, paid_minutes=480)


class _Result:
    def __init__(self, data):
        self.data = data


class _Query:
    def __init__(self, db, name):
        self.db, self.name = db, name
        self.op, self.payload = "select", None
        self.filters, self.ins, self.ranges = [], [], []

    def select(self, *_a, **_k):
        return self

    def insert(self, payload, **_k):
        self.op, self.payload = "insert", payload
        return self

    def delete(self, **_k):
        self.op = "delete"
        return self

    def eq(self, col, val):
        self.filters.append((col, val))
        return self

    def is_(self, col, val):
        assert val == "null"
        return self.eq(col, None)

    def in_(self, col, vals):
        self.ins.append((col, {str(v) for v in vals}))
        return self

    def gte(self, col, val):
        self.ranges.append((col, ">=", str(val)))
        return self

    def lte(self, col, val):
        self.ranges.append((col, "<=", str(val)))
        return self

    def limit(self, *_a, **_k):
        return self

    def _hit(self):
        def matches(row):
            if not all(str(row.get(c)) == str(v) for c, v in self.filters):
                return False
            if not all(str(row.get(c)) in vals for c, vals in self.ins):
                return False
            for col, op, val in self.ranges:
                cell = str(row.get(col) or "")
                if op == ">=" and cell < val:
                    return False
                if op == "<=" and cell > val:
                    return False
            return True
        return [r for r in self.db.tables.setdefault(self.name, []) if matches(r)]

    def execute(self):
        rows = self.db.tables.setdefault(self.name, [])
        if self.op == "insert":
            made = self.payload if isinstance(self.payload, list) else [self.payload]
            for row in made:
                row.setdefault("id", f"{self.name}-{len(rows) + 1}")
                rows.append(row)
            return _Result(made)
        if self.op == "delete":
            hit = self._hit()
            self.db.tables[self.name] = [r for r in rows if r not in hit]
            return _Result(hit)
        return _Result(self._hit())


class FakeDB:
    def __init__(self, tables=None):
        self.tables = tables or {}

    def table(self, name):
        return _Query(self, name)


def make_db(*, occupied=False, status="draft"):
    tables = {
        "roster_versions": [{"id": "v1", "facility_id": "f1", "status": status}],
        "staff": [
            {"id": "s1", "facility_id": "f1", "rank": "CW", "primary_unit_id": None},
            {"id": "s2", "facility_id": "f1", "rank": "CW", "primary_unit_id": None},
        ],
        "shifts": [],
        "shift_assignments": [],
        "leave_roster_changes": [],
        "manual_override_log": [],
        "audit_logs": [],
    }
    if occupied:
        tables["shifts"].append({
            "id": "sh-old", "facility_id": "f1", "roster_version_id": "v1",
            "date": "2027-01-04", "shift_type": "P", "is_working": True,
        })
        tables["shift_assignments"].append({
            "id": "as-old", "facility_id": "f1", "shift_id": "sh-old",
            "staff_id": "s1", "status": "assigned", "tasks": [],
        })
    return FakeDB(tables)


def bulk(db, **kw):
    args = dict(
        facility_id="f1", roster_version_id="v1", staff_ids=["s1", "s2"],
        date_start=START, date_end=date(2027, 1, 8), shift_type="A",
        shift_def=SHIFT_DEF, weekdays=[0, 1, 2, 3, 4], changed_by="p1",
    )
    args.update(kw)
    return roster_svc.bulk_assign(db, **args)


def test_bulk_assign_creates_staff_by_weekday_cells():
    db = make_db()
    result = bulk(db)
    assert result["created"] == 10  # 2 staff x Mon-Fri
    assert result["updated"] == 0
    assert result["skipped"] == []
    assert len(db.tables["shift_assignments"]) == 10
    assert any(r["action"] == "bulk_assign" for r in db.tables["audit_logs"])


def test_bulk_assign_skips_occupied_unless_overwrite():
    db = make_db(occupied=True)
    result = bulk(db)
    assert result["created"] == 9
    assert len(result["skipped"]) == 1
    assert result["skipped"][0]["staff_id"] == "s1"
    assert "already" in result["skipped"][0]["reason"]

    db = make_db(occupied=True)
    result = bulk(db, overwrite=True)
    assert result["created"] == 9
    assert result["updated"] == 1
    assert result["skipped"] == []


def test_bulk_assign_refuses_published_version_and_unknown_staff():
    with pytest.raises(ValueError, match="read-only"):
        bulk(make_db(status="published"))
    with pytest.raises(ValueError, match="staff member not found"):
        bulk(make_db(), staff_ids=["s1", "ghost"])
    with pytest.raises(ValueError, match="roster version not found"):
        bulk(make_db(), roster_version_id="nope")


def test_bulk_request_validation():
    base = dict(roster_version_id="v1", staff_ids=["s1"],
                date_start="2027-01-04", date_end="2027-01-08", shift_type="A")
    BulkAssignRequest(**base)
    with pytest.raises(ValidationError):
        BulkAssignRequest(**{**base, "date_end": "2027-01-01"})
    with pytest.raises(ValidationError):
        BulkAssignRequest(**{**base, "weekdays": [7]})
    with pytest.raises(ValidationError):
        BulkAssignRequest(**{**base, "staff_ids": ["s1", "s1"]})
    with pytest.raises(ValidationError):  # > 1000 cells
        BulkAssignRequest(**{**base, "staff_ids": [f"s{i}" for i in range(100)],
                             "date_end": "2027-02-14"})


def _ctx(role="SCHEDULER"):
    return AuthCtx(
        token="t", client=object(),
        profile=Profile(id="p1", facility_id="f1", email="mgr@example.com",
                        role=role),
    )


@pytest.fixture
def client():
    app.dependency_overrides[get_ctx] = lambda: _ctx()
    yield TestClient(app, raise_server_exceptions=False)
    app.dependency_overrides.pop(get_ctx, None)


def test_bulk_assign_endpoint_contract(client, monkeypatch):
    monkeypatch.setattr(roster_router.svc, "get_shift_defs",
                        lambda client, fid: [SHIFT_DEF])
    monkeypatch.setattr(
        roster_router.svc, "bulk_assign",
        lambda client, **kw: {"created": 3, "updated": 1,
                              "skipped": [{"staff_id": "s1",
                                           "date": date(2027, 1, 4),
                                           "reason": "cell already has a shift"}],
                              "assignment_ids": ["a1", "a2", "a3", "a4"]})
    monkeypatch.setattr(roster_router.scheduling_svc,
                        "sync_task_rows_for_assignment", lambda *a: None)
    response = client.post("/shifts/bulk-assign", json={
        "roster_version_id": "v1", "staff_ids": ["s1", "s2"],
        "date_start": "2027-01-04", "date_end": "2027-01-05",
        "shift_type": "A", "weekdays": [0, 1],
    })
    assert response.status_code == 200
    body = response.json()
    assert body["created"] == 3 and body["updated"] == 1
    assert body["skipped"][0]["reason"] == "cell already has a shift"


def test_bulk_assign_endpoint_rejects_unknown_shift_and_frontline(client, monkeypatch):
    monkeypatch.setattr(roster_router.svc, "get_shift_defs",
                        lambda client, fid: [SHIFT_DEF])
    response = client.post("/shifts/bulk-assign", json={
        "roster_version_id": "v1", "staff_ids": ["s1"],
        "date_start": "2027-01-04", "date_end": "2027-01-04",
        "shift_type": "ZZZ",
    })
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "unknown_shift_type"

    app.dependency_overrides[get_ctx] = lambda: _ctx(role="FRONTLINE")
    response = client.post("/shifts/bulk-assign", json={
        "roster_version_id": "v1", "staff_ids": ["s1"],
        "date_start": "2027-01-04", "date_end": "2027-01-04",
        "shift_type": "A",
    })
    assert response.status_code == 403
