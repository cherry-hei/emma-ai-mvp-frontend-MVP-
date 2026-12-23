-- A duty approval can change after API validation, without editing any shift.
-- Serialize it with reviewed publication and invalidate affected drafts only.
create function public.refresh_naac_draft_on_duty_lock()
returns trigger
language plpgsql
security definer
set search_path = pg_catalog, public
as $$
declare
    affected record;
    prior_guard text := current_setting('emma.roster_content_guard', true);
begin
    for affected in
        select distinct f.id, change.day
        from (values (old.facility_id, old.date, old.released_at),
                     (new.facility_id, new.date, new.released_at)) as change(home, day, released)
        join public.facilities f on f.id = change.home
        where f.code = 'NAAC' and change.released is null
        order by f.id, change.day
    loop
        perform id from public.facilities where id = affected.id for no key update;
        perform set_config('emma.roster_content_guard', 'allowed', true);
        update public.roster_versions v
        set content_updated_at = clock_timestamp()
        from public.roster_periods p
        where v.facility_id = affected.id and p.facility_id = affected.id
          and v.period_id = p.id and v.status = 'draft'
          and affected.day between p.period_start and p.period_end;
        perform set_config('emma.roster_content_guard', coalesce(prior_guard, 'denied'), true);
    end loop;
    return null;
end;
$$;

revoke all on function public.refresh_naac_draft_on_duty_lock() from public, anon, authenticated;

create trigger trg_naac_duty_lock_review
after insert or update or delete on public.roster_cell_locks
for each row execute function public.refresh_naac_draft_on_duty_lock();
