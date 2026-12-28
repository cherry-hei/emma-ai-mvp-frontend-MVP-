"""Roster read/write: pivots the shift/assignment model into the staff × day grid, plus manual CRUD and publish."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from . import audit
from ..constants import AssignmentStatus, OverrideAction, PublishEvent, RosterStatus
from ..models import RosterCell, RosterGrid, RosterRow, ShiftDef, StaffLite
from ._common import as_date, assignments_for_shifts, check_revision, version_rows
from .organisations import org_id_for


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _delete_shift_if_empty(client, shift_id: str) -> None:
    """Drop the shift only when no assignments remain. shift_id is ON DELETE CASCADE,
    so deleting a shift shared by sibling assignments (required_count > 1) would wipe
    their cells."""
    # SQL: select id from shift_assignments where shift_id = :shift_id limit 1
    remaining = (client.table("shift_assignments").select("id")
                 .eq("shift_id", shift_id).limit(1).execute().data)
    if not remaining:
        # SQL: delete from shifts where id = :shift_id
        client.table("shifts").delete().eq("id", shift_id).execute()


def _latest_version(client, facility_id: str, period_id: str | None = None,
                    version_type: str | None = "manual", version_id: str | None = None):
    """Newest roster version for a facility/period. Defaults to ``manual`` so generated
    A/B/C options don't hijack the main view; pass ``version_type=None`` for any, or an
    explicit ``version_id`` for a specific option."""
    if version_id:
        # SQL: select * from roster_versions where id = :version_id
        query = (client.table("roster_versions").select("*")
                 .eq("facility_id", facility_id).eq("id", version_id))
        if period_id:
            query = query.eq("period_id", period_id)
        rows = query.execute().data
        return rows[0] if rows else None
    # SQL: select * from roster_versions
    #      where facility_id = :facility_id
    #        [and period_id = :period_id]        -- when period_id is given
    #        [and version_type = :version_type]  -- unless version_type is None
    #      order by created_at desc
    #      limit 1
    q = client.table("roster_versions").select("*").eq("facility_id", facility_id)
    if period_id:
        q = q.eq("period_id", period_id)
    if version_type:
        q = q.eq("version_type", version_type)
    rows = q.order("created_at", desc=True).limit(1).execute().data
    return rows[0] if rows else None


def get_roster_grid(client, facility_id: str, period_id: str | None = None, *,
                    version_type: str | None = "manual", version_id: str | None = None) -> RosterGrid:
    ver = _latest_version(client, facility_id, period_id,
                          version_type=version_type, version_id=version_id)
    if not ver:
        return RosterGrid()

    # The grid is assembled from four flat reads and pivoted in Python below; there is
    # no single query that returns the staff × day shape the UI wants.
    period = None
    if ver.get("period_id"):
        # SQL: select * from roster_periods where id = :period_id
        p = client.table("roster_periods").select("*").eq("id", ver["period_id"]).execute().data
        period = p[0] if p else None

    # SQL: select * from shifts where roster_version_id = :version_id
    shifts = version_rows(client, facility_id, ver["id"], version=ver)
    shift_by_id = {s["id"]: s for s in shifts}
    shift_ids = list(shift_by_id)

    assigns = []
    if shift_ids:
        assigns = assignments_for_shifts(client, shift_ids)
    check_revision(client, facility_id, ver)

    # SQL: select s.*, jsonb_build_object('name', u.name) as unit
    #      from staff s
    #      left join facility_units u on u.id = s.primary_unit_id
    #      where s.facility_id = :facility_id
    #      order by s.created_at
    staff_rows = (client.table("staff").select("*, unit:facility_units(name)")
                  .eq("facility_id", facility_id).order("created_at").execute().data)

    dates = sorted({s["date"] for s in shifts})
    cell_by: dict[tuple[str, str], tuple[dict, dict]] = {}
    for a in assigns:
        sh = shift_by_id.get(a["shift_id"])
        if sh and a.get("staff_id"):
            cell_by[(a["staff_id"], sh["date"])] = (sh, a)

    rows: list[RosterRow] = []
    for st in staff_rows:
        unit = st.get("unit") or {}
        cells: list[RosterCell] = []
        for d in dates:
            pair = cell_by.get((st["id"], d))
            if pair:
                sh, a = pair
                cells.append(RosterCell(
                    date=d, shift_type=sh["shift_type"], is_working=sh["is_working"],
                    tasks=a.get("tasks") or [], assignment_id=a["id"], shift_id=sh["id"],
                ))
            else:
                cells.append(RosterCell(date=d))
        rows.append(RosterRow(
            staff=StaffLite(
                id=st["id"], name=st["name"], name_en=st.get("name_en"),
                rank=st["rank"], employment_type=st["employment_type"],
                unit_name=unit.get("name"),
            ),
            cells=cells,
        ))

    from .scheduling import list_facility_events

    event_start = (period or {}).get("period_start") or (dates[0] if dates else None)
    event_end = (period or {}).get("period_end") or (dates[-1] if dates else None)
    events = list_facility_events(
        client, facility_id, date_from=event_start, date_to=event_end,
    ) if event_start and event_end else []

    return RosterGrid(
        version_id=ver["id"], period_id=ver.get("period_id"), status=ver["status"],
        content_updated_at=ver.get("content_updated_at"),
        period_start=(period or {}).get("period_start"),
        period_end=(period or {}).get("period_end"),
        dates=dates, rows=rows, events=events,
    )


def get_shift_defs(client, facility_id: str) -> list[ShiftDef]:
    # SQL: select * from shift_definitions
    #      where org_id = :org_id          -- the charity's dictionary, not the home's
    #      order by is_working desc        -- working codes first, OFF/leave last
    rows = (client.table("shift_definitions").select("*")
            .eq("org_id", org_id_for(client, facility_id))
            .order("is_working", desc=True)
            .execute().data)
    facility = (client.table("facilities").select("code")
                .eq("id", facility_id).limit(1).execute().data)
    if not facility:
        raise ValueError("facility not found")
    if facility[0]["code"] == "NAAC":
        from ..importers.naac import active_shift_codes
        allowed = active_shift_codes()
        rows = [{**row, "available_for_assignment": row["shift_type"] in allowed}
                for row in rows]
    return [ShiftDef.model_validate(r) for r in rows]


def list_task_definitions(client, facility_id: str) -> list[dict]:
    """Facility-scoped task-code dictionary; template rows (facility_id null) are shared."""
    # SQL: select * from task_definitions
    #      where (facility_id = :facility_id or facility_id is null)   -- null = template
    #        and active = true
    #      order by task_code
    return (client.table("task_definitions").select("*")
            .or_(f"org_id.eq.{org_id_for(client, facility_id)},facility_id.is.null")
            .eq("active", True).order("task_code").execute().data)


# ── periods / versions ──────────────────────────────────────────────────────
def list_periods(client, facility_id: str) -> list[dict]:
    # SQL: select * from roster_periods
    #      where facility_id = :facility_id
    #      order by period_start desc
    return (client.table("roster_periods").select("*")
            .eq("facility_id", facility_id).order("period_start", desc=True)
            .execute().data)


def create_period(client, *, facility_id, period_start, period_end, cycle_type="28day",
                  created_by=None, create_manual_version=True):
    """Create a roster period and, by default, a blank 'manual' version to hang shifts
    on (the grid, manual edit and solver all need one and nothing else bootstraps it)."""
    # A backwards period reads as an empty one, and the grid then looks like it
    # lost the shifts rather than never having a day to show them on.
    if as_date(period_end) < as_date(period_start):
        raise ValueError("period_end must not be before period_start")
    # SQL: insert into roster_periods
    #        (facility_id, period_start, period_end, cycle_type, status)
    #      values (:facility_id, :period_start, :period_end, :cycle_type, 'planning')
    #      returning *
    period = (client.table("roster_periods").insert({
        "facility_id": facility_id, "period_start": str(period_start),
        "period_end": str(period_end), "cycle_type": cycle_type, "status": "planning",
    }).execute().data[0])
    version = None
    if create_manual_version:
        # SQL: insert into roster_versions
        #        (facility_id, period_id, version_type, label, status, created_by)
        #      values (:facility_id, :period_id, 'manual', 'Manual roster',
        #              'draft', :created_by)
        #      returning *
        version = (client.table("roster_versions").insert({
            "facility_id": facility_id, "period_id": period["id"],
            "version_type": "manual", "label": "Manual roster",
            "status": RosterStatus.DRAFT, "created_by": created_by,
        }).execute().data[0])
    audit.record(client, facility_id=facility_id, action="create",
                 entity_table="roster_periods", entity_id=period["id"],
                 after={"period_start": str(period_start), "period_end": str(period_end),
                        "cycle_type": cycle_type,
                        "roster_version_id": version["id"] if version else None},
                 actor_profile_id=created_by)
    return period, version


def list_versions(client, facility_id: str, period_id: str | None = None) -> list[dict]:
    # SQL: select * from roster_versions
    #      where facility_id = :facility_id
    #        [and period_id = :period_id]   -- when period_id is given
    #      order by created_at desc
    q = client.table("roster_versions").select("*").eq("facility_id", facility_id)
    if period_id:
        q = q.eq("period_id", period_id)
    return q.order("created_at", desc=True).execute().data


# ── manual edit (CRUD) ──────────────────────────────────────────────────────
def _require_unreserved_cell(client, facility_id, roster_version_id, staff_id, day):
    """An approved request must be revoked before its cell can be edited."""
    held = (client.table("leave_roster_changes").select("id")
            .eq("facility_id", facility_id)
            .eq("roster_version_id", roster_version_id)
            .eq("staff_id", staff_id).eq("date", str(day))
            .is_("restored_at", "null").limit(1).execute().data)
    if held:
        raise ValueError("revoke the approved request before editing this roster cell")


def set_cell(client, *, facility_id, roster_version_id, staff_id, date, shift_type,
             shift_def: ShiftDef, tasks=None, changed_by=None):
    """Upsert one staff/day cell (create/replace shift + assignment) and log to manual_override_log."""
    _require_unreserved_cell(client, facility_id, roster_version_id, staff_id, date)
    tasks = tasks or []
    staff_rows = (client.table("staff").select("id,rank,primary_unit_id")
                  .eq("facility_id", facility_id).eq("id", staff_id)
                  .execute().data)
    if not staff_rows:
        raise ValueError("staff member not found")
    staff = staff_rows[0]
    # SQL: select id from shifts
    #      where roster_version_id = :roster_version_id and date = :date
    existing_shifts = (client.table("shifts").select("id")
                       .eq("roster_version_id", roster_version_id).eq("date", str(date))
                       .execute().data)
    existing_shift_ids = [s["id"] for s in existing_shifts]
    old = None
    if existing_shift_ids:
        # SQL: select * from shift_assignments
        #      where shift_id = any(:existing_shift_ids) and staff_id = :staff_id
        found = assignments_for_shifts(client, existing_shift_ids,
                                       staff_id=staff_id)
        old = found[0] if found else None
        for a in found:  # clear any prior cell for this staff/day
            # SQL: delete from shift_assignments where id = :assignment_id
            # (one statement per row rather than `id = any(...)`, because each
            #  deletion is followed by the empty-shift check below)
            client.table("shift_assignments").delete().eq("id", a["id"]).execute()
            _delete_shift_if_empty(client, a["shift_id"])

    # SQL: insert into shifts
    #        (facility_id, roster_version_id, date, shift_type, start_time, end_time,
    #         cross_midnight, is_working, segments, paid_minutes)
    #      values (:facility_id, :roster_version_id, :date, :shift_type,
    #              :start_time, :end_time, :cross_midnight, :is_working,
    #              :segments::jsonb, :paid_minutes)
    #      returning id
    shift_id = (client.table("shifts").insert({
        "facility_id": facility_id, "roster_version_id": roster_version_id,
        "date": str(date), "shift_type": shift_type,
        "start_time": shift_def.start_time, "end_time": shift_def.end_time,
        "cross_midnight": shift_def.cross_midnight,
        "is_working": shift_def.is_working,
        "unit_id": staff.get("primary_unit_id"),
        "required_rank": staff.get("rank"),
        # a manually placed A/N cell must keep its split-shift shape
        "segments": shift_def.segments, "paid_minutes": shift_def.paid_minutes,
    }).execute().data[0]["id"])

    # SQL: insert into shift_assignments (facility_id, shift_id, staff_id, status, tasks)
    #      values (:facility_id, :shift_id, :staff_id, 'assigned', :tasks)
    #      returning id
    assignment_id = (client.table("shift_assignments").insert({
        "facility_id": facility_id, "shift_id": shift_id, "staff_id": staff_id,
        "role": staff.get("rank"),
        "status": AssignmentStatus.ASSIGNED, "tasks": tasks,
    }).execute().data[0]["id"])

    # SQL: insert into manual_override_log
    #        (facility_id, roster_version_id, shift_assignment_id, action,
    #         before_json, after_json, changed_by)
    #      values (:facility_id, :roster_version_id, :assignment_id,
    #              case when :old is not null then 'update' else 'create' end,
    #              :before_json::jsonb, :after_json::jsonb, :changed_by)
    #      returning *
    client.table("manual_override_log").insert({
        "facility_id": facility_id, "roster_version_id": roster_version_id,
        "shift_assignment_id": assignment_id,
        "action": OverrideAction.UPDATE if old else OverrideAction.CREATE,
        "before_json": json.loads(json.dumps(old, default=str)) if old else None,
        "after_json": {"shift_type": shift_type, "tasks": tasks},
        "changed_by": changed_by,
    }).execute()
    # manual_override_log feeds the acceptance KPI; the audit trail is separate
    # evidence and has to carry the edit too.
    audit.record(client, facility_id=facility_id,
                 action="update" if old else "create",
                 entity_table="shift_assignments", entity_id=assignment_id,
                 before=old,
                 after={"roster_version_id": roster_version_id, "staff_id": staff_id,
                        "date": str(date), "shift_type": shift_type, "tasks": tasks},
                 actor_profile_id=changed_by)
    return assignment_id


def bulk_assign(client, *, facility_id, roster_version_id, staff_ids,
                date_start, date_end, shift_type, shift_def: ShiftDef,
                weekdays=None, overwrite=False, changed_by=None) -> dict:
    """Assign one shift type to many staff over a date range (bulk rostering).

    Pre-validates the version and every staff member before writing anything,
    then upserts cell by cell through :func:`set_cell` so manual-override and
    audit logging stay identical to single-cell edits. Existing cells are
    skipped (reported, not clobbered) unless ``overwrite`` is set; a reserved
    (approved-request) cell is likewise skipped with its reason instead of
    aborting the whole batch.
    """
    version_rows = (client.table("roster_versions").select("id,status")
                    .eq("facility_id", facility_id).eq("id", roster_version_id)
                    .limit(1).execute().data)
    if not version_rows:
        raise ValueError("roster version not found")
    if str(version_rows[0].get("status")) == RosterStatus.PUBLISHED:
        raise ValueError("published roster version is read-only")

    staff_rows = (client.table("staff").select("id")
                  .eq("facility_id", facility_id)
                  .in_("id", list(staff_ids)).execute().data)
    known = {row["id"] for row in staff_rows}
    missing = [sid for sid in staff_ids if sid not in known]
    if missing:
        raise ValueError(f"staff member not found: {missing[0]}")

    start, end = as_date(date_start), as_date(date_end)
    dates = [
        start + timedelta(days=offset)
        for offset in range((end - start).days + 1)
        if not weekdays or (start + timedelta(days=offset)).weekday() in set(weekdays)
    ]

    # Existing cells in range, so created vs updated vs skipped is exact.
    existing_shifts = (client.table("shifts").select("id,date")
                       .eq("roster_version_id", roster_version_id)
                       .gte("date", str(start)).lte("date", str(end))
                       .execute().data)
    shift_date = {row["id"]: str(row["date"])[:10] for row in existing_shifts}
    occupied: set[tuple[str, str]] = set()
    if shift_date:
        for assignment in assignments_for_shifts(client, list(shift_date)):
            if assignment.get("staff_id"):
                occupied.add((assignment["staff_id"], shift_date[assignment["shift_id"]]))

    created = updated = 0
    skipped: list[dict] = []
    assignment_ids: list[str] = []
    for staff_id in staff_ids:
        for day in dates:
            key = (staff_id, str(day))
            if key in occupied and not overwrite:
                skipped.append({"staff_id": staff_id, "date": day,
                                "reason": "cell already has a shift"})
                continue
            try:
                assignment_id = set_cell(
                    client, facility_id=facility_id,
                    roster_version_id=roster_version_id, staff_id=staff_id,
                    date=day, shift_type=shift_type, shift_def=shift_def,
                    tasks=[], changed_by=changed_by,
                )
            except ValueError as exc:
                skipped.append({"staff_id": staff_id, "date": day,
                                "reason": str(exc)})
                continue
            assignment_ids.append(assignment_id)
            if key in occupied:
                updated += 1
            else:
                created += 1
            occupied.add(key)
    audit.record(
        client, facility_id=facility_id, action="bulk_assign",
        entity_table="shift_assignments", entity_id=None,
        after={"roster_version_id": roster_version_id, "shift_type": shift_type,
               "date_start": str(start), "date_end": str(end),
               "staff_count": len(staff_ids), "created": created,
               "updated": updated, "skipped": len(skipped)},
        actor_profile_id=changed_by,
    )
    return {"created": created, "updated": updated, "skipped": skipped,
            "assignment_ids": assignment_ids}


def clear_cell(client, *, facility_id, roster_version_id, staff_id, date, changed_by=None):
    _require_unreserved_cell(client, facility_id, roster_version_id, staff_id, date)
    # SQL: select id from shifts
    #      where roster_version_id = :roster_version_id and date = :date
    existing_shifts = (client.table("shifts").select("id")
                       .eq("roster_version_id", roster_version_id).eq("date", str(date))
                       .execute().data)
    ids = [s["id"] for s in existing_shifts]
    if not ids:
        return
    # SQL: select * from shift_assignments
    #      where shift_id = any(:shift_ids) and staff_id = :staff_id
    found = assignments_for_shifts(client, ids, staff_id=staff_id)
    for a in found:
        # SQL: delete from shift_assignments where id = :assignment_id
        client.table("shift_assignments").delete().eq("id", a["id"]).execute()
        _delete_shift_if_empty(client, a["shift_id"])
        # SQL: insert into manual_override_log
        #        (facility_id, roster_version_id, action, before_json, changed_by)
        #      values (:facility_id, :roster_version_id, 'delete',
        #              :before_json::jsonb, :changed_by)
        #      returning *
        client.table("manual_override_log").insert({
            "facility_id": facility_id, "roster_version_id": roster_version_id,
            "action": OverrideAction.DELETE,
            "before_json": json.loads(json.dumps(a, default=str)),
            "changed_by": changed_by,
        }).execute()
        audit.record(client, facility_id=facility_id, action="delete",
                     entity_table="shift_assignments", entity_id=a["id"],
                     before=a,
                     after={"roster_version_id": roster_version_id,
                            "staff_id": staff_id, "date": str(date)},
                     actor_profile_id=changed_by)


# ── publish workflow ────────────────────────────────────────────────────────
def _audit_publish(client, facility_id: str, roster_version_id: str,
                   published: dict, created_by) -> None:
    audit.record(client, facility_id=facility_id, action="publish",
                 entity_table="roster_versions", entity_id=roster_version_id,
                 after={"status": published.get("status"),
                        "published_at": published.get("published_at"),
                        "period_id": published.get("period_id")},
                 actor_profile_id=created_by)


def publish_version(client, *, facility_id, roster_version_id, created_by=None,
                    reviewed_digest=None, validation_run_id=None):
    """Make one validated version operative for its period.

    Production clients use the database function so archiving the old operative
    version and publishing the target are one transaction. The audit row is
    written here rather than in that function, so both paths leave the same
    evidence. The small fallback keeps in-memory/offline adapters useful while
    preserving the same single-operative semantics.
    """
    rpc = getattr(client, "rpc", None)
    if callable(rpc):
        params = {
            "p_facility_id": facility_id,
            "p_roster_version_id": roster_version_id,
            "p_created_by": created_by,
        }
        function = "publish_roster_version"
        if reviewed_digest:
            function = "publish_reviewed_roster_version"
            params.update(p_reviewed_digest=reviewed_digest, p_validation_run_id=validation_run_id)
        result = rpc(function, params).execute()
        rows = result.data or []
        published = rows if isinstance(rows, dict) else (rows[0] if rows else None)
        if not published:
            raise ValueError("roster version not found")
        _audit_publish(client, facility_id, roster_version_id, published, created_by)
        return published

    # Offline adapter fallback. The production RPC above is atomic; here the
    # explicit facility/period predicates still prevent cross-tenant updates.
    target_rows = (
        client.table("roster_versions")
        .select("*")
        .eq("id", roster_version_id)
        .eq("facility_id", facility_id)
        .limit(1)
        .execute()
        .data
    )
    if not target_rows:
        raise ValueError("roster version not found")
    target = target_rows[0]
    period_id = target.get("period_id")
    if not period_id:
        raise ValueError("a roster period is required for publication")
    prior = (
        client.table("roster_versions")
        .update({"status": RosterStatus.ARCHIVED})
        .eq("facility_id", facility_id)
        .eq("period_id", period_id)
        .eq("status", RosterStatus.PUBLISHED)
        .execute()
        .data
    )
    _ = prior  # returned rows are useful to richer adapters, but not required here
    published_at = _now()
    updated = (
        client.table("roster_versions")
        .update({
            "status": RosterStatus.PUBLISHED,
            "published_at": published_at,
        })
        .eq("id", roster_version_id)
        .eq("facility_id", facility_id)
        .eq("period_id", period_id)
        .execute()
        .data
    )
    if not updated:
        raise ValueError("roster version not found")
    # SQL: insert into roster_publish_events
    #        (facility_id, roster_version_id, event_type, created_by)
    #      values (:facility_id, :roster_version_id, 'publish', :created_by)
    #      returning *
    client.table("roster_publish_events").insert({
        "facility_id": facility_id, "roster_version_id": roster_version_id,
        "event_type": PublishEvent.PUBLISH, "created_by": created_by,
    }).execute()
    _audit_publish(client, facility_id, roster_version_id, updated[0], created_by)
    return updated[0]


def notify_published(client, facility_id: str, roster_version_id: str) -> list[dict]:
    """Tell everyone rostered in a version that it is now the operative one.

    SA.4b lists "roster changes" among the push triggers, and publish is the only
    roster write that changes the shifts a care worker is expected to turn up for
    - a draft edit is the scheduler still thinking. Notifying per cell edit would
    also mean a notification per keystroke of a rebuild.

    One notification per person, not per shift: publishing a six-week NAAC cycle
    touches around forty shifts for a frontline worker, and forty buzzes for one
    scheduler action is a reason to turn notifications off.

    Individual pushes are best effort, so one unreachable recipient does not cost
    the rest theirs. The caller guards the whole call for the same reason at a
    coarser grain: by the time this runs the publish has committed.
    """
    from . import notifications as notify        # local: keeps the graph acyclic

    # SQL: select id, date from shifts where roster_version_id = :roster_version_id
    shifts = version_rows(client, facility_id, roster_version_id, select="id,date")
    if not shifts:
        return []

    assigned = assignments_for_shifts(client, [s["id"] for s in shifts])
    staff_ids = {a["staff_id"] for a in assigned if a.get("staff_id")}
    if not staff_ids:
        return []

    dates = sorted(str(s["date"])[:10] for s in shifts if s.get("date"))
    span = f"{dates[0]} - {dates[-1]}" if dates else ""

    out = []
    for staff_id in sorted(staff_ids):
        try:
            out.append(notify.push(
                client, facility_id, staff_id=staff_id,
                event_type="roster_published",
                title="Your roster has been published",
                body=span,
                related_type="roster_version", related_id=roster_version_id,
            ))
        except Exception:  # noqa: BLE001 - see docstring
            continue
    return out


def save_draft(client, *, facility_id, roster_version_id, created_by=None):
    # SQL: insert into roster_publish_events
    #        (facility_id, roster_version_id, event_type, created_by)
    #      values (:facility_id, :roster_version_id, 'save_draft', :created_by)
    #      returning *
    client.table("roster_publish_events").insert({
        "facility_id": facility_id, "roster_version_id": roster_version_id,
        "event_type": PublishEvent.SAVE_DRAFT, "created_by": created_by,
    }).execute()
