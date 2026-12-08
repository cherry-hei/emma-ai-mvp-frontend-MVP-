-- The NAAC staffing instructions identify E and kitchen as tasks, not shift codes.
-- Keep the old rule row for audit and publish a new version for each changed rule.
do $$
declare
    prior record;
    updated_config jsonb;
begin
    for prior in
        select r.* from rule_definitions r
        join facilities f on f.id = r.facility_id
        where f.code = 'NAAC' and r.active
          and r.rule_code in ('shift_sequence', 'night_chain')
    loop
        updated_config := null;
        if prior.rule_code = 'shift_sequence'
           and prior.config_json #> '{forbidden_after,0,shift}' = '["A230*","*E"]'::jsonb
           and prior.config_json #> '{no_consecutive,0,codes}' = '["A130","A230E"]'::jsonb then
            updated_config := jsonb_set(
                jsonb_set(
                    jsonb_set(prior.config_json, '{forbidden_before,0,shift}',
                        '["AN","A7N*","G7SN*","G7N10","G7N1015","G7xN1015"]'::jsonb),
                    '{forbidden_after}',
                    '[{"shift":["A230*"],"required_tasks":["e"],"forbidden":["A7","A7X","A7S","A7#"],"reason":"A7 cannot follow an A230 shift carrying E duty."}]'::jsonb),
                '{no_consecutive}',
                '[{"task_pairs":[["e","廚"]],"task_shift_patterns":{"e":["A230*"]},"reason":"Kitchen duty and A230 E duty cannot fall on consecutive days."}]'::jsonb);
        elsif prior.rule_code = 'night_chain'
              and prior.config_json -> 'night_shift_types' =
                  '["AN","N","N10","N1015","N1030","K10"]'::jsonb then
            -- The source requires NO then O after AN (combined day/night)
            -- duties. It does not establish that chain for ordinary N/K duties.
            updated_config := prior.config_json ||
                '{"night_shift_types":["AN","A7N10","G7N10","G7N1015","A7N1015","G7xN1015"],"sleep_codes":["NO"],"day_off_codes":["O"],"chain_employment_types":["local_ft"],"an_monthly_limit":0,"nurse_night_monthly_limit":0,"cooldown_ranks":[]}'::jsonb;
        end if;

        if updated_config is not null then
            update rule_definitions set active = false, updated_at = now()
            where id = prior.id;
            insert into rule_definitions (
                facility_id, rule_code, name, description, severity,
                config_json, config_version, effective_from, effective_to, active
            ) values (
                prior.facility_id, prior.rule_code, prior.name,
                'NAAC staffing instructions, 8 Dec 2026; replaces rule version '
                    || prior.config_version,
                prior.severity, updated_config, prior.config_version + 1,
                prior.effective_from, prior.effective_to, true
            );
        end if;
    end loop;

    -- NAAC was provisioned after migration 18 on some deployments. Seed only
    -- absent rules; customised rules are validated below rather than replaced.
    insert into rule_definitions (facility_id, rule_code, severity, config_json, description)
    select f.id, 'shift_sequence', 'hard',
        '{"max_consecutive_working_days":8,"forbidden_before":[{"shift":["AN","A7N*","G7SN*","G7N10","G7N1015","G7xN1015"],"forbidden":["P*"]}],"forbidden_after":[{"shift":["A230*"],"required_tasks":["e"],"forbidden":["A7","A7X","A7S","A7#"]}],"no_consecutive":[{"task_pairs":[["e","廚"]],"task_shift_patterns":{"e":["A230*"]}}]}'::jsonb,
        'NAAC staffing instructions, 8 Dec 2026; explicit task assignments required'
    from facilities f where f.code = 'NAAC'
      and not exists (select 1 from rule_definitions r
                      where r.facility_id = f.id and r.rule_code = 'shift_sequence');

    insert into rule_definitions (facility_id, rule_code, severity, config_json, description)
    select f.id, 'night_chain', 'hard',
        '{"night_shift_types":["AN","A7N10","G7N10","G7N1015","A7N1015","G7xN1015"],"sleep_codes":["NO"],"day_off_codes":["O"],"chain_employment_types":["local_ft"],"an_monthly_limit":0,"nurse_night_monthly_limit":0,"cooldown_ranks":[]}'::jsonb,
        'NAAC AN duties require NO then O; 8 Dec 2026 staffing instructions'
    from facilities f where f.code = 'NAAC'
      and not exists (select 1 from rule_definitions r
                      where r.facility_id = f.id and r.rule_code = 'night_chain');

    if exists (select 1 from facilities where code = 'NAAC') and (
        not exists (
            select 1 from rule_definitions r join facilities f on f.id = r.facility_id
            where f.code = 'NAAC' and r.active and r.rule_code = 'shift_sequence'
              and r.config_json #> '{forbidden_after,0,required_tasks}' = '["e"]'::jsonb
              and r.config_json #> '{no_consecutive,0,task_pairs}' = '[["e","廚"]]'::jsonb
        ) or not exists (
            select 1 from rule_definitions r join facilities f on f.id = r.facility_id
            where f.code = 'NAAC' and r.active and r.rule_code = 'night_chain'
              and r.config_json -> 'night_shift_types' ? 'A7N10'
              and r.config_json -> 'night_shift_types' ? 'G7xN1015'
        )
    ) then
        raise exception 'NAAC sequence config differs from the reviewed baseline';
    end if;
end $$;
