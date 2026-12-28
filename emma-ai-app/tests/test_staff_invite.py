import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from emma_core.services.invites import invite_staff, InviteError
import pytest

class Q:
    def __init__(self, db, table): self.db, self.table, self.filters = db, table, {}
    def select(self, *a): return self
    def eq(self, k, v): self.filters[k]=v; return self
    def limit(self, n): return self
    def insert(self, row, **kw): self.row=row; return self
    def execute(self):
        class R: pass
        r=R()
        if hasattr(self,'row'):
            row=dict(self.row); row.setdefault('id', f"{self.table}-1")
            self.db.setdefault(self.table,[]).append(row); r.data=[row]; r.count=1
        else:
            r.data=[x for x in self.db.get(self.table,[]) if all(x.get(k)==v for k,v in self.filters.items())]
            r.count=len(r.data)
        return r

class AuthAdmin:
    def __init__(self, db): self.db=db
    def create_user(self, payload):
        self.db['auth_payload']=payload
        class U: id='auth-1'
        class C: user=U()
        return C()
    def delete_user(self, uid): self.db['deleted']=uid

class Fake:
    def __init__(self): self.db={}; self.auth=type('A',(),{'admin':AuthAdmin(self.db)})()
    def table(self, name): return Q(self.db, name)

PAYLOAD={"email":"New@Example.com","name":"陳大文","rank":"CW","role":"staff"}

def test_invite_creates_staff_auth_profile_audit():
    f=Fake(); out=invite_staff(f, facility_id="fac-1", org_id="org-1", caller_role="OWNER", payload=PAYLOAD, actor_profile_id="p0", actor_email="boss@x.com")
    assert out["email"]=="new@example.com" and out["temporary_password"].startswith("Emma-")
    assert f.db["staff"][0]["facility_id"]=="fac-1"
    assert f.db["users_profile"][0]["staff_id"]=="staff-1"
    assert f.db["users_profile"][0]["org_id"]=="org-1"
    assert f.db["auth_payload"]["user_metadata"]["must_change_password"] is True
    assert f.db["audit_logs"][0]["reason"]=="manager_invite"
    assert out["temporary_password"] not in str(f.db["audit_logs"])

def test_clerk_cannot_grant_admin():
    with pytest.raises(InviteError) as e:
        invite_staff(Fake(), facility_id="f", org_id=None, caller_role="ADMIN_CLERK", payload={**PAYLOAD,"role":"admin"})
    assert e.value.status==403

def test_duplicate_email_409():
    f=Fake(); f.db["users_profile"]=[{"id":"x","email":"new@example.com"}]
    with pytest.raises(InviteError) as e:
        invite_staff(f, facility_id="f", org_id=None, caller_role="OWNER", payload=PAYLOAD)
    assert e.value.status==409

def test_link_existing_staff_other_facility_404():
    f=Fake(); f.db["staff"]=[{"id":"s1","facility_id":"other"}]
    with pytest.raises(InviteError) as e:
        invite_staff(f, facility_id="fac-1", org_id=None, caller_role="OWNER", payload={**PAYLOAD,"staff_id":"s1"})
    assert e.value.status==404
