"""Manager-invited staff login accounts.

Creates, in the caller's facility only: a staff record (or links an existing
one), a Supabase Auth user with a one-time temporary password, and the
users_profile row that binds auth user -> facility + role + staff record.
The temporary password is returned once to the inviting manager to hand over;
it is never stored or audited. The new user must change it on first login
(user_metadata.must_change_password). Email invite links need SMTP configured
in Supabase, which is not assumed here.
"""
from __future__ import annotations

import secrets
import string

from . import audit

# DB check constraint admits legacy spellings only.
INVITABLE_ROLES = ("staff", "admin", "scheduler", "superintendent")
PRIVILEGED_ROLES = ("admin", "superintendent")


class InviteError(ValueError):
    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code, self.status = code, status


def _temp_password() -> str:
    alphabet = string.ascii_letters + string.digits
    return "Emma-" + "".join(secrets.choice(alphabet) for _ in range(14)) + "!9"


def invite_staff(service_client, *, facility_id: str, org_id: str | None,
                 caller_role: str | None, payload: dict,
                 actor_profile_id: str | None = None,
                 actor_email: str | None = None) -> dict:
    email = str(payload["email"]).strip().lower()
    role = payload.get("role") or "staff"
    if role not in INVITABLE_ROLES:
        raise InviteError("invalid_role", f"role must be one of {INVITABLE_ROLES}", 422)
    # Privilege escalation guard: only OWNER/superintendent may grant
    # admin/superintendent. Clerk (ADMIN_CLERK) may invite frontline staff.
    if role in PRIVILEGED_ROLES and caller_role not in ("OWNER", "superintendent"):
        raise InviteError("forbidden_role", "Only the superintendent may grant admin roles.", 403)

    existing = (service_client.table("users_profile").select("id,email")
                .eq("email", email).limit(1).execute().data)
    if existing:
        raise InviteError("already_exists", "An account with this email already exists.", 409)

    # Staff record: link existing (must belong to caller's facility) or create.
    staff_id = payload.get("staff_id")
    if staff_id:
        rows = (service_client.table("staff").select("id")
                .eq("facility_id", facility_id).eq("id", staff_id)
                .limit(1).execute().data)
        if not rows:
            raise InviteError("staff_not_found", "Staff record not found in your facility.", 404)
    else:
        row = {"facility_id": facility_id, "name": str(payload["name"]).strip(),
               "name_en": payload.get("name_en"), "rank": payload["rank"],
               "employment_type": payload.get("employment_type") or "local_ft",
               "status": "active"}
        row = {k: v for k, v in row.items() if v is not None}
        staff_id = service_client.table("staff").insert(row).execute().data[0]["id"]

    temp_password = _temp_password()
    try:
        created = service_client.auth.admin.create_user({
            "email": email, "password": temp_password, "email_confirm": True,
            "user_metadata": {"must_change_password": True, "facility_id": facility_id},
        })
        auth_user_id = created.user.id
    except Exception as exc:  # noqa: BLE001
        raise InviteError("auth_create_failed", "Could not create login account.", 502) from exc

    profile_row = {"auth_user_id": auth_user_id, "facility_id": facility_id,
                   "email": email, "role": role, "staff_id": staff_id}
    if org_id:
        profile_row["org_id"] = org_id
    try:
        profile = service_client.table("users_profile").insert(profile_row).execute().data[0]
    except Exception as exc:  # rollback auth user so retry is clean
        try:
            service_client.auth.admin.delete_user(auth_user_id)
        except Exception:  # noqa: BLE001
            pass
        raise InviteError("profile_create_failed", "Could not link account to facility.", 502) from exc

    audit.record(service_client, facility_id=facility_id, action="create",
                 entity_table="users_profile", entity_id=profile["id"],
                 after={"email": email, "role": role, "staff_id": staff_id},
                 actor_profile_id=actor_profile_id, actor_email=actor_email,
                 reason="manager_invite")
    return {"email": email, "role": role, "staff_id": staff_id,
            "profile_id": profile["id"], "facility_id": facility_id,
            "temporary_password": temp_password, "must_change_password": True}
