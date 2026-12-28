"""Auth helpers: sign in and resolve the caller's facility + role."""
from __future__ import annotations

from supabase import create_client

from ..config import settings
from ..models import Profile


def sign_in(email: str, password: str):
    """Return (client, session); the client is bound to the user's token so RLS applies."""
    client = create_client(settings.supabase_url, settings.supabase_anon_key)
    res = client.auth.sign_in_with_password({"email": email, "password": password})
    client.postgrest.auth(res.session.access_token)
    return client, res.session


def refresh_session(refresh_token: str):
    """Exchange a refresh token for a fresh session (new access + refresh token).

    Powers POST /auth/refresh so the frontend can keep a session alive silently
    instead of forcing a re-login when the short-lived access token expires.
    """
    client = create_client(settings.supabase_url, settings.supabase_anon_key)
    res = client.auth.refresh_session(refresh_token)
    client.postgrest.auth(res.session.access_token)
    return client, res.session


def get_profile(client, auth_user_id: str) -> Profile | None:
    # SQL: select p.*, jsonb_build_object('code', f.code, 'name', f.name) as facility,
    #             jsonb_build_object('id', o.id, 'code', o.code, 'name', o.name) as organisation
    #      from users_profile p
    #      left join facilities f on f.id = p.facility_id
    #      left join organisations o on o.id = p.org_id
    #      where p.auth_user_id = :auth_user_id
    #      limit 1
    rows = (client.table("users_profile")
            .select("*, facility:facilities(code,name), organisation:organisations(id,code,name)")
            .eq("auth_user_id", auth_user_id).limit(1).execute().data)
    return Profile.model_validate(rows[0]) if rows else None


class CurrentPasswordError(ValueError):
    """The supplied current password did not verify."""


class PasswordUpdateError(ValueError):
    """Supabase Auth rejected the new password (policy etc.)."""


def change_password(email: str, current_password: str, new_password: str) -> None:
    """Verify the current password, then update it via Supabase Auth.

    Verification is a fresh sign-in with the current password (the caller's
    bearer token alone never authorises a password change, so a stolen token
    cannot lock the owner out). The update runs on that freshly verified
    session via ``auth.update_user`` - no service-role key involved.
    Passwords are never logged or returned.
    """
    try:
        client, session = sign_in(email, current_password)
    except Exception as exc:  # noqa: BLE001 - never echo the raw auth error
        raise CurrentPasswordError("current password is incorrect") from exc
    try:
        client.auth.set_session(session.access_token, session.refresh_token)
        client.auth.update_user({"password": new_password})
    except Exception as exc:  # noqa: BLE001
        raise PasswordUpdateError(
            "new password was rejected; choose a longer, different password"
        ) from exc
