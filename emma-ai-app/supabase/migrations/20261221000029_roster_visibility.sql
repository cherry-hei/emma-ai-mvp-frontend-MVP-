-- Keep the existing facility restrictions. Published duties are needed for
-- colleagues and shift swaps. Only the assignee can see their own draft.
-- This lookup avoids a policy cycle between shifts and shift_assignments.
create or replace function public.is_published_shift(p_shift_id uuid)
returns boolean
language sql stable security definer
set search_path = ''
as $$
    select exists (
        select 1
        from public.shifts s
        join public.roster_versions v
          on v.id = s.roster_version_id and v.facility_id = s.facility_id
        where s.id = p_shift_id
          and s.facility_id = public.current_facility_id()
          and v.status = 'published'
    );
$$;
revoke all on function public.is_published_shift(uuid) from public, anon;
grant execute on function public.is_published_shift(uuid) to authenticated;

create policy assignment_visibility on public.shift_assignments
    as restrictive for select to authenticated
    using (
        (select public.current_role_name()) in ('superintendent', 'admin', 'scheduler', 'hr', 'auditor')
        or staff_id = (select public.current_staff_id())
        or public.is_published_shift(shift_id)
    );

create policy shift_visibility on public.shifts
    as restrictive for select to authenticated
    using (
        (select public.current_role_name()) in ('superintendent', 'admin', 'scheduler', 'hr', 'auditor')
        or public.is_published_shift(id)
        or exists (
            select 1 from public.shift_assignments a
            where a.shift_id = shifts.id and a.facility_id = shifts.facility_id
              and a.staff_id = (select public.current_staff_id())
        )
    );

-- History contains shift, staff and task details even after a draft changes.
-- General audit reads follow Feature.AUDIT_LOG. Editors also use the separate
-- override history for roster changes and approval metrics.
create policy audit_visibility on public.audit_logs
    as restrictive for select to authenticated
    using ((select public.current_role_name()) in ('superintendent', 'hr', 'auditor'));

create policy override_visibility on public.manual_override_log
    as restrictive for select to authenticated
    using ((select public.current_role_name()) in ('superintendent', 'admin', 'scheduler', 'hr', 'auditor'));

-- Staff can submit requests, never write the underlying roster directly.
do $$
declare
    target text;
    editor constant text := $policy$(select public.current_role_name()) in ('superintendent', 'admin', 'scheduler')$policy$;
begin
    foreach target in array array['shifts', 'shift_assignments', 'roster_periods', 'manual_override_log'] loop
        execute format('create policy editor_insert on public.%I as restrictive for insert to authenticated with check (%s)', target, editor);
        execute format('create policy editor_update on public.%I as restrictive for update to authenticated using (%s) with check (%s)', target, editor, editor);
        execute format('create policy editor_delete on public.%I as restrictive for delete to authenticated using (%s)', target, editor);
    end loop;
end;
$$;

-- Preserve the publication locks and fresh validation checks from migration 10.
-- A named owner must authorize each call, including service role calls.
create or replace function public.publish_roster_version(
    p_facility_id uuid,
    p_roster_version_id uuid,
    p_created_by uuid
)
returns setof roster_versions
language plpgsql
security definer
set search_path = public, auth
as $$
declare
    target roster_versions%rowtype;
    validation_run roster_validation_runs%rowtype;
    caller_profile_id uuid;
    jwt_role text := coalesce(
        auth.role(),
        current_setting('request.jwt.claim.role', true)
    );
begin
    -- Only the API's service client may execute the state transition. The API
    -- has already authenticated the manager and completed a fresh validation;
    -- browser clients cannot reuse an old run after external policy inputs move.
    if jwt_role is distinct from 'service_role' then
        raise exception using
            errcode = '42501',
            message = 'not permitted to publish this roster';
    end if;
    if p_created_by is null or not exists (
        select 1
        from users_profile up
        where up.id = p_created_by
          and up.facility_id = p_facility_id
          and up.role in ('superintendent', 'OWNER')
    ) then
        raise exception using
            errcode = '42501',
            message = 'only the facility owner may publish';
    end if;

    select *
    into target
    from roster_versions
    where id = p_roster_version_id
      and facility_id = p_facility_id;
    if not found then
        raise exception using
            errcode = 'P0002',
            message = 'roster version not found';
    end if;
    if target.period_id is null then
        raise exception using
            errcode = '23514',
            message = 'a roster period is required for publication';
    end if;

    -- A period-row lock is the transaction-wide serialization point. Taking
    -- it before any version-row locks avoids two concurrent publishers each
    -- holding a different target while waiting for the other.
    perform id
    from roster_periods
    where id = target.period_id
      and facility_id = p_facility_id
    for update;

    -- Refresh and lock the target after acquiring the period serialization
    -- lock; a content edit completed just before us may have advanced its
    -- content_updated_at timestamp.
    select *
    into target
    from roster_versions
    where id = p_roster_version_id
      and facility_id = p_facility_id
    for update;

    select *
    into validation_run
    from roster_validation_runs
    where facility_id = p_facility_id
      and roster_version_id = p_roster_version_id
      and status = 'passed'
      and hard_violation_count = 0
      and completed_at is not null
      and completed_at >= target.content_updated_at
      and source_content_updated_at = target.content_updated_at
    order by completed_at desc nulls last, created_at desc, id desc
    limit 1;
    if not found or exists (
        select 1
        from violation_log violation
        where violation.validation_run_id = validation_run.id
          and violation.severity = 'hard'
          and not violation.resolved
    ) then
        raise exception using
            errcode = '23514',
            message = 'a passed deterministic validation is required';
    end if;
    if exists (
        select 1
        from roster_option_scores score
        where score.roster_version_id = p_roster_version_id
          and score.facility_id = p_facility_id
          and (
              score.constraint_score < 60
              or score.hard_violation_count > 0
          )
    ) then
        raise exception using
            errcode = '23514',
            message = 'the generated roster does not meet the publish score';
    end if;

    -- Lock every sibling in stable UUID order. Concurrent publishers for the
    -- same period therefore serialize before touching the partial unique index.
    perform id
    from roster_versions
    where facility_id = p_facility_id
      and period_id = target.period_id
    order by id
    for update;

    perform set_config('emma.publish_guard', 'allowed', true);
    update roster_versions
    set status = 'archived'
    where facility_id = p_facility_id
      and period_id = target.period_id
      and status = 'published'
      and id <> p_roster_version_id;

    update roster_versions
    set status = 'published',
        published_at = clock_timestamp()
    where id = p_roster_version_id
      and facility_id = p_facility_id;

    caller_profile_id := p_created_by;

    insert into roster_publish_events (
        facility_id,
        roster_version_id,
        event_type,
        created_by
    ) values (
        p_facility_id,
        p_roster_version_id,
        'publish',
        caller_profile_id
    );
    perform set_config('emma.publish_guard', 'denied', true);

    return query
    select *
    from roster_versions
    where id = p_roster_version_id;
end;
$$;

revoke all on function public.publish_roster_version(uuid, uuid, uuid)
from public, anon, authenticated;
grant execute on function public.publish_roster_version(uuid, uuid, uuid)
to service_role;

do $$
begin
    if has_function_privilege('anon', 'public.publish_roster_version(uuid,uuid,uuid)', 'execute')
       or has_function_privilege('authenticated', 'public.publish_roster_version(uuid,uuid,uuid)', 'execute') then
        raise exception 'Publication RPC still callable by browser roles';
    end if;
end;
$$;
