-- Keep the same lock order as publish_roster_version. Both calls run in
-- one transaction, so another editor cannot substitute a different revision.
create or replace function public.publish_reviewed_roster_version(
    p_facility_id uuid,
    p_roster_version_id uuid,
    p_created_by uuid,
    p_validation_run_id uuid,
    p_reviewed_digest text
)
returns setof public.roster_versions
language plpgsql
security invoker
set search_path = pg_catalog, public
as $$
declare
    locked_period uuid;
    revision timestamptz;
begin
    select p.id into locked_period
    from public.roster_periods p
    join public.roster_versions v on v.period_id = p.id and v.facility_id = p.facility_id
    where v.id = p_roster_version_id and p.facility_id = p_facility_id
    for update of p;

    select content_updated_at into revision
    from public.roster_versions
    where facility_id = p_facility_id and id = p_roster_version_id
      and period_id = locked_period and status = 'draft'
    for update;

    perform 1 from public.roster_validation_runs
    where id = p_validation_run_id
      and facility_id = p_facility_id and roster_version_id = p_roster_version_id
      and validated_by = p_created_by and roster_digest = p_reviewed_digest
      and source_content_updated_at = revision and completed_at >= revision
      and status = 'passed' and hard_violation_count = 0
    for share;
    if not found then
        raise exception using errcode = 'PT409',
            message = 'Roster changed. Reload and review the current draft before publishing.';
    end if;

    -- The existing function checks the owner, option score and hard violations.
    return query select * from public.publish_roster_version(
        p_facility_id, p_roster_version_id, p_created_by
    );
end;
$$;

revoke all on function public.publish_reviewed_roster_version(uuid, uuid, uuid, uuid, text)
    from public, anon, authenticated;
grant execute on function public.publish_reviewed_roster_version(uuid, uuid, uuid, uuid, text)
    to service_role;
