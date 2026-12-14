-- Preserve the literal NAAC rank. Existing AW and PCW records are distinct.
alter type public.staff_rank add value if not exists 'WA';
alter type public.staff_rank add value if not exists 'WW';
alter type public.staff_rank add value if not exists 'PW';

alter type public.staff_rank add value if not exists 'UIC';
alter type public.staff_rank add value if not exists 'WM';
alter type public.staff_rank add value if not exists 'COOK';

-- Keep staff_tenant in force. A shared enum must not enable these new ranks
-- on another home's staff records, even through direct authenticated writes.
create policy naac_staff_ranks on public.staff as restrictive
    for all to authenticated using (true)
    with check (
        rank::text not in ('WA', 'WW', 'PW', 'UIC', 'WM', 'COOK')
        or exists (select 1 from public.facilities f
                   where f.id = staff.facility_id and f.code = 'NAAC')
    );
