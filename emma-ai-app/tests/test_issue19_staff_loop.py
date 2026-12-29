"""Issue #19: staff replacement inbox, push config/status, AL/DO balance,
and Alert Centre verification.

Fakes only - no live DB, no Firebase. What is *not* proven here: real FCM
delivery (needs a provisioned Firebase project + VAPID key) and the deployed
Alert Centre against production data.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date

import pytest

from emma_core.services import incidents, leave_balance, push
from emma_core.services import replacement_offers as offers


class _Query:
    def __init__(self, store, name):
        self.store, self.name = store, name
        self.filters, self.payload, self.mode = [], None, "select"
        self.any_of = None
        self.not_null = []

    def select(self, *_a, **_k):
        return self

    def insert(self, payload, **_k):
        self.mode, self.payload = "insert", payload
        return self

    def update(self, payload, **_k):
        self.mode, self.payload = "update", payload
        return self

    def upsert(self, payload, **_k):
        self.mode, self.payload = "upsert", payload
        return self

    def eq(self, col, val):
        self.filters.append((col, val))
        return self

    def neq(self, col, val):
        self.filters.append(("!=", col, val))
        return self

    def in_(self, col, vals):
        self.any_of = (col, list(vals))
        return self

    @property
    def not_(self):
        return self

    def is_(self, col, _val):
        self.not_null.append(col)
        return self

    def order(self, *_a, **_k):
        return self

    def limit(self, *_a, **_k):
        return self

    def _match(self, row):
        if self.any_of and row.get(self.any_of[0]) not in self.any_of[1]:
            return False
        if any(row.get(c) is None for c in self.not_null):
            return False
        for f in self.filters:
            if f[0] == "!=":
                if row.get(f[1]) == f[2]:
                    return False
            elif row.get(f[0]) != f[1]:
                return False
        return True

    def execute(self):
        rows = self.store[self.name]
        if self.mode in ("insert", "upsert"):
            if self.mode == "upsert":
                hit = [r for r in rows if r.get("token") == self.payload.get("token")]
                if hit:
                    hit[0].update(self.payload)
                    return type("R", (), {"data": [hit[0]], "count": 1})()
            made = {"id": f"{self.name}-{len(rows) + 1}", **self.payload}
            rows.append(made)
            return type("R", (), {"data": [made], "count": 1})()
        hit = [r for r in rows if self._match(r)]
        if self.mode == "update":
            for row in hit:
                row.update(self.payload)
        return type("R", (), {"data": hit, "count": len(hit)})()


class FakeDB:
    def __init__(self, **tables):
        self.store = defaultdict(list)
        for name, rows in tables.items():
            self.store[name].extend(rows)

    def table(self, name):
        return _Query(self.store, name)


# ── AL/DO fiscal-year balance ────────────────────────────────────────────────
def _leave_db(**extra):
    return FakeDB(
        leave_requests=[
            # Approved AL spanning the fiscal-year start: only 2 days fall
            # inside FY2026 (1 Apr 2026-31 Mar 2027).
            {"facility_id": "f1", "staff_id": "s1", "leave_type": "AL",
             "status": "approved", "date_start": "2026-03-30",
             "date_end": "2026-04-02"},
            {"facility_id": "f1", "staff_id": "s1", "leave_type": "AL",
             "status": "pending", "date_start": "2026-08-03",
             "date_end": "2026-08-05"},
            {"facility_id": "f1", "staff_id": "s1", "leave_type": "AL",
             "status": "rejected", "date_start": "2026-09-01",
             "date_end": "2026-09-04"},
            {"facility_id": "f1", "staff_id": "s1", "leave_type": "DO",
             "status": "approved", "date_start": "2026-05-01",
             "date_end": "2026-05-01"},
            {"facility_id": "f1", "staff_id": "s1", "leave_type": "DO",
             "status": "reviewed", "date_start": "2027-03-31",
             "date_end": "2027-04-02"},
            # Another staff member / facility must never leak in.
            {"facility_id": "f1", "staff_id": "s2", "leave_type": "AL",
             "status": "approved", "date_start": "2026-06-01",
             "date_end": "2026-06-10"},
            {"facility_id": "f2", "staff_id": "s1", "leave_type": "AL",
             "status": "approved", "date_start": "2026-06-01",
             "date_end": "2026-06-10"},
        ],
        **extra,
    )


def test_balance_clips_to_fiscal_year_and_splits_used_pending(monkeypatch):
    monkeypatch.setattr(leave_balance, "_settings_entitlement", lambda _t: None)
    out = leave_balance.leave_balance(
        _leave_db(), "f1", "s1", on=date(2026, 12, 29))
    assert out["fiscal_year_start"] == "2026-04-01"
    assert out["fiscal_year_end"] == "2027-03-31"
    assert out["AL"]["used"] == 2
    assert out["AL"]["pending"] == 3
    assert out["DO"]["used"] == 1
    assert out["DO"]["pending"] == 1  # clipped at 31 Mar


def test_balance_unconfigured_entitlement_is_honest_null(monkeypatch):
    monkeypatch.setattr(leave_balance, "_settings_entitlement", lambda _t: None)
    out = leave_balance.leave_balance(
        _leave_db(), "f1", "s1", on=date(2026, 12, 29))
    for line in (out["AL"], out["DO"]):
        assert line["entitlement"] is None
        assert line["remaining"] is None
        assert line["entitlement_source"] == "unconfigured"


def test_balance_facility_configured_entitlement_remaining():
    db = _leave_db(facility_json_configs=[{
        "facility_id": "f1", "config_key": "leave_entitlements",
        "active": True, "config_json": {"AL": 14, "DO": 52},
    }])
    out = leave_balance.leave_balance(db, "f1", "s1", on=date(2026, 12, 29))
    assert out["AL"]["entitlement"] == 14
    assert out["AL"]["remaining"] == 12
    assert out["AL"]["remaining_after_pending"] == 9
    assert out["DO"]["remaining"] == 51
    assert out["AL"]["entitlement_source"] == "facility_config"


def test_balance_leave_rules_entitlement_and_custom_fiscal_start():
    db = _leave_db(rule_definitions=[{
        "facility_id": "f1", "rule_code": "leave_rules", "active": True,
        "config_version": 2,
        "config_json": {"al_entitlement_days": 10, "do_entitlement_days": 20,
                        "fiscal_start_month": 1, "fiscal_start_day": 1},
    }])
    out = leave_balance.leave_balance(db, "f1", "s1", on=date(2026, 12, 29))
    assert out["fiscal_year_start"] == "2026-01-01"
    assert out["AL"]["used"] == 4  # whole Mar-Apr request inside calendar FY
    assert out["AL"]["remaining"] == 6
    assert out["AL"]["entitlement_source"] == "leave_rules"


# ── push config / status / subscribe flow ────────────────────────────────────
def test_push_public_config_reports_missing_without_secrets(monkeypatch):
    from emma_core.config import settings
    for attr in ("firebase_api_key", "firebase_messaging_sender_id",
                 "firebase_app_id", "firebase_vapid_key", "fcm_project_id",
                 "fcm_service_account_json", "fcm_access_token"):
        monkeypatch.setattr(settings, attr, "")
    out = push.public_config()
    assert out["configured"] is False
    assert out["server_configured"] is False
    assert out["vapid_configured"] is False
    assert out["vapid_key"] is None
    assert "firebase_vapid_key" in out["missing"]
    assert not any("service_account" in k or "access_token" in k for k in out)


def test_push_public_config_complete_vapid(monkeypatch):
    from emma_core.config import settings
    monkeypatch.setattr(settings, "firebase_api_key", "public-key")
    monkeypatch.setattr(settings, "fcm_project_id", "emma-test")
    monkeypatch.setattr(settings, "firebase_messaging_sender_id", "123")
    monkeypatch.setattr(settings, "firebase_app_id", "1:123:web:abc")
    monkeypatch.setattr(settings, "firebase_vapid_key", "BPublicVapid")
    monkeypatch.setattr(settings, "fcm_service_account_json", "")
    monkeypatch.setattr(settings, "fcm_access_token", "")
    out = push.public_config()
    assert out["configured"] is True
    assert out["vapid_configured"] is True
    assert out["vapid_key"] == "BPublicVapid"
    assert out["missing"] == []
    # Client can mint a token but the server cannot send yet - reported apart.
    assert out["server_configured"] is False


def test_push_subscribe_flow_registers_then_status_counts_without_token():
    from emma_core.services import notifications as notify
    db = FakeDB(push_subscriptions=[])
    notify.register_device(db, "f1", token="tok-1", platform="web",
                           staff_id="s1", profile_id="p1")
    # Re-registering the same device refreshes, never duplicates.
    notify.register_device(db, "f1", token="tok-1", platform="web",
                           staff_id="s1", profile_id="p1")
    status = push.subscription_status(db, "f1", staff_id="s1")
    assert status["subscribed"] is True
    assert status["active_subscriptions"] == 1
    assert "tok-1" not in str(status)
    # Revoked devices do not count as subscribed.
    db.store["push_subscriptions"][0]["revoked_at"] = "2026-12-29T00:00:00Z"
    assert push.subscription_status(db, "f1", staff_id="s1")["subscribed"] is False
    assert push.subscription_status(db, "f1", staff_id="nobody") == {
        "subscribed": False, "active_subscriptions": 0,
        "platforms": [], "last_seen_at": None}


# ── staff replacement inbox ──────────────────────────────────────────────────
def _offer_db():
    return FakeDB(
        sl_incidents=[{"id": "inc1", "facility_id": "f1", "staff_id": "absent",
                       "shift_id": "sh1", "replacement_status": "open",
                       "date": "2026-12-30", "incident_type": "SL"}],
        shifts=[{"id": "sh1", "facility_id": "f1", "date": "2026-12-30",
                 "shift_type": "P", "start_time": "13:30:00",
                 "end_time": "21:30:00"}],
        replacement_offers=[{
            "id": "off1", "facility_id": "f1", "incident_id": "inc1",
            "shift_id": "sh1", "offered_staff_id": "s1", "offered_by": "mgr",
            "status": "pending", "note": "please cover",
            "created_at": "2026-12-29T00:00:00Z",
        }],
        notifications=[],
    )


def test_staff_inbox_names_the_shift_being_offered():
    rows = offers.list_offers(_offer_db(), "f1", staff_id="s1")
    assert len(rows) == 1
    assert rows[0]["shift_date"] == "2026-12-30"
    assert rows[0]["shift_type"] == "P"
    assert rows[0]["shift_window"] == "13:30-21:30"
    assert offers.list_offers(_offer_db(), "f1", staff_id="someone-else") == []


def test_staff_accept_then_cannot_flip_answer(monkeypatch):
    sent = []
    monkeypatch.setattr(offers.notify, "push",
                        lambda *a, **k: sent.append(k) or {"id": "n"})
    db = _offer_db()
    out = offers.respond(db, "f1", "off1", staff_id="s1", accept=True)
    assert out["status"] == "accepted"
    assert sent and sent[0]["profile_id"] == "mgr"
    with pytest.raises(ValueError):
        offers.respond(db, "f1", "off1", staff_id="s1", accept=False)


def test_staff_decline_records_note(monkeypatch):
    monkeypatch.setattr(offers.notify, "push", lambda *a, **k: {"id": "n"})
    out = offers.respond(_offer_db(), "f1", "off1", staff_id="s1",
                         accept=False, note="on nights")
    assert out["status"] == "declined"
    assert out["response_note"] == "on nights"


# ── Alert Centre verification ────────────────────────────────────────────────
def test_alert_centre_derives_cover_and_certificate_alerts(monkeypatch):
    monkeypatch.setattr(incidents, "hk_today", lambda: date(2026, 12, 29))
    monkeypatch.setattr(incidents, "list_incidents", lambda *a, **k: [{
        "id": "inc1", "incident_type": "SL", "name_en": "Chan", "name": "陳",
        "rank": "CW", "shift_type": "P", "shift_window": "13:30-21:30",
        "unit_name": "F3", "date": "2026-12-29",
    }])
    monkeypatch.setattr(incidents, "staff_by_id", lambda *a, **k: {
        "s1": {"name_en": "Lee", "name": "李", "unit": {"name": "F3"}}})
    monkeypatch.setattr(incidents, "resolve_period", lambda *a, **k: None)
    monkeypatch.setattr(incidents, "_hour_overruns", lambda *a, **k: [])
    db = FakeDB(staff_certificates=[
        {"facility_id": "f1", "staff_id": "s1", "cert_type": "RN licence",
         "expiry_date": "2027-01-05"},   # 7 days: urgent
        {"facility_id": "f1", "staff_id": "s1", "cert_type": "First aid",
         "expiry_date": "2028-01-01"},   # outside warn window: no alert
    ])
    alerts = incidents.active_alerts(db, "f1")
    kinds = [(a["kind"], a["urgent"]) for a in alerts]
    assert ("cover", True) in kinds
    assert ("certificate", True) in kinds
    assert len(alerts) == 2
    cover = next(a for a in alerts if a["kind"] == "cover")
    assert cover["incident_id"] == "inc1"  # Alert Centre can open the modal
    assert alerts[0]["urgent"] is True     # urgent first


def test_alert_centre_empty_when_nothing_open(monkeypatch):
    monkeypatch.setattr(incidents, "hk_today", lambda: date(2026, 12, 29))
    monkeypatch.setattr(incidents, "list_incidents", lambda *a, **k: [])
    monkeypatch.setattr(incidents, "staff_by_id", lambda *a, **k: {})
    monkeypatch.setattr(incidents, "resolve_period", lambda *a, **k: None)
    monkeypatch.setattr(incidents, "_hour_overruns", lambda *a, **k: [])
    assert incidents.active_alerts(FakeDB(staff_certificates=[]), "f1") == []
