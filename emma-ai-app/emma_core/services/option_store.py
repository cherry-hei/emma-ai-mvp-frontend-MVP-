"""Atomic persistence for six-week NAAC solver drafts."""
from __future__ import annotations

from datetime import datetime, timedelta

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

from ..config import settings


class GenerationConflict(ValueError):
    pass


def _input_revision(conn, facility, source_id):
    """Compare row versions, including inserts and deletions, without fetching staff data.

    The source and published cycles have their own content revision triggers.
    Solver policies, permissions and dated staffing inputs do not.
    """
    groups = {
        "facility_id = %(fid)s": (
            "staff", "staff_contracts", "staff_qualifications", "facility_units",
            "leave_requests", "leave_balances", "roster_cell_locks", "daily_resident_counts",
            "facility_events", "event_staffing_requirements", "floor_min_staffing_rules",
            "future_debt_ledger", "roi_settings", "roster_periods",
        ),
        "facility_id = %(fid)s or facility_id is null": (
            "rule_definitions", "staffing_ratio_rules", "calendar_days",
        ),
        "org_id = (select org_id from public.facilities where id = %(fid)s)": (
            "shift_definitions", "task_definitions",
        ),
        "facility_id = %(fid)s and (status = 'published' or version_type = 'manual')": (
            "roster_versions",
        ),
        """facility_id = %(fid)s and roster_version_id in (
            select id from public.roster_versions where facility_id = %(fid)s
              and (version_type = 'manual' or status = 'published' or id = %(source)s)
        )""": ("task_assignments",),
    }
    columns = [
        sql.SQL("(select array_agg((xmin::text, ctid)::text order by ctid) from public.{} where {})")
        .format(sql.Identifier(table), sql.SQL(where))
        for where, tables in groups.items() for table in tables
    ]
    return conn.execute(sql.SQL("select ") + sql.SQL(", ").join(columns),
                        {"fid": facility, "source": source_id}).fetchone()


def input_revision(facility, source_id):
    with psycopg.connect(settings.database_url, connect_timeout=10) as conn:
        conn.execute("set local role service_role")
        return _input_revision(conn, facility, source_id)


def _insert(conn, table, rows):
    if not rows:
        return
    # Explicit columns preserve DB defaults for IDs, timestamps and audit fields.
    columns = sql.SQL(", ").join(map(sql.Identifier, rows[0]))
    query = sql.SQL("""
        insert into public.{table} ({columns})
        select {columns} from jsonb_populate_recordset(null::public.{table}, %s)
    """).format(table=sql.Identifier(table), columns=columns)
    conn.execute(query, (Jsonb(rows),))


def save(request, job_id, source, batches, result, revision):
    with psycopg.connect(settings.database_url, connect_timeout=10, prepare_threshold=None) as conn:
        save_transaction(conn, request, job_id, source, batches, result, revision)


def save_transaction(conn, request, job_id, source, batches, result, revision):
    """Hold locks during the bulk insert only. A stale job cannot retire new drafts."""
    conn.execute("set local role service_role")
    conn.execute("set local lock_timeout = '5s'")
    conn.execute("set local statement_timeout = '25s'")
    facility, period = request.facility_id, request.period_id
    if source.facility_id != facility or source.period_id != period:
        raise GenerationConflict("Roster source does not match this period.")
    lock = conn.execute("""
        select id from public.facilities where id=%s and code='NAAC' for update
    """, (facility,)).fetchone()
    if not lock:
        raise GenerationConflict("Facility changed. Reload the roster.")
    job = conn.execute("""
        select j.created_at from public.optimization_jobs j
        where j.id=%s and j.facility_id=%s and j.period_id=%s and j.status='running'
          and not exists (
            select 1 from public.optimization_jobs newer
            where newer.facility_id=j.facility_id and newer.period_id=j.period_id
              and newer.created_at>j.created_at and newer.status in ('running','completed')
          ) for update
    """, (job_id, facility, period)).fetchone()
    if not job:
        raise GenerationConflict("A newer generation is available. Refresh the roster.")
    current = conn.execute("""
        select v.id from public.roster_versions v
        join public.roster_periods p on p.id=v.period_id and p.facility_id=v.facility_id
        where v.id=%s and v.facility_id=%s and v.period_id=%s
          and v.content_updated_at=%s and v.status <> 'archived'
          and p.period_start=%s and p.period_end=%s for update of p,v
    """, (source.roster_version_id, facility, period, source.version_content_updated_at,
          source.period_start, source.period_end)).fetchone()
    neighbours = conn.execute("""
        select v.id::text, v.content_updated_at from public.roster_versions v
        join public.roster_periods p on p.id=v.period_id and p.facility_id=v.facility_id
        where v.facility_id=%s and v.status='published'
          and (p.period_end=%s or p.period_start=%s) for share of v
    """, (facility, source.period_start - timedelta(days=1),
          source.period_end + timedelta(days=1))).fetchall()
    if not current or dict(neighbours) != {
        row["id"]: datetime.fromisoformat(row["revision"]) for row in source.adjacent_revisions
    }:
        raise GenerationConflict("Roster changed while generating. Please refresh and try again.")

    if not revision or _input_revision(conn, facility, source.roster_version_id) != revision:
        raise GenerationConflict("Scheduling inputs changed. Refresh before generating again.")
    if batches and request.writeback.archive_previous_auto:
        modes = [b["roster_versions"][0]["version_type"] for b in batches]
        conn.execute("""
            update public.roster_versions set status='archived'
            where facility_id=%s and period_id=%s and status='draft'
              and version_type::text=any(%s) and version_type in ('A','B','C')
        """, (facility, period, modes))
    for batch in batches:
        for table, rows in batch.items():
            _insert(conn, table, rows)
    if _input_revision(conn, facility, source.roster_version_id) != revision:
        raise GenerationConflict("Scheduling inputs changed during save. Please refresh.")
    conn.execute("""
        update public.optimization_jobs set status='completed', result_json=%s, completed_at=now()
        where id=%s and facility_id=%s and period_id=%s
    """, (Jsonb(result), job_id, facility, period))
