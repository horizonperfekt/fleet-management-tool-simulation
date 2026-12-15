-- Unified: every fault, from two channels (same pattern as int_cleaning).
--   1. the fault log (the fault system's export), most faults
--   2. faults the intake assistant read in reports, only when the fault log doesn't have them
--
-- Fault log rows get a fault type from the shared taxonomy:
-- The fault log files faults under legacy codes. Three cases:
--   1. the code means one fault type (e.g. WC11 -> TLT-02)          -> type_method 'code'
--   2. the code is shared (DR10 = door won't close OR won't open), or
--      it's the catch-all XX99: read the note with keyword rules     -> type_method 'text'
--   3. no rule (or more than one) matches, e.g. 'DOOR FAULT'         -> type_method 'ambiguous'
--      (shared code: the system is still known) or 'unknown' (XX99)
-- Case 3 is left open on purpose: rules don't guess. The intake assistant / LLM can try later.

with faults as (

    select * from {{ ref('stg_fault_log') }}

),

code_candidates as (

    -- every fault type a row's legacy code could mean (none for XX99)
    select f.fault_ref, m.fault_type
    from faults f
    join {{ ref('legacy_code_map') }} m using (legacy_code)

),

n_candidates as (

    select fault_ref, count(*) as n, string_agg(fault_type, '|' order by fault_type) as candidates
    from code_candidates
    group by fault_ref

),

rule_matches as (

    -- keyword rules on the note, only for rows the code alone can't settle,
    -- and (for shared codes) only rules for one of the code's fault types
    select f.fault_ref, r.fault_type
    from faults f
    left join n_candidates c using (fault_ref)
    join {{ ref('fault_note_rules') }} r
        on regexp_matches(upper(f.fault_text), r.pattern)
    where coalesce(c.n, 0) != 1
      and (c.n is null or r.fault_type in (
              select fault_type from code_candidates cc where cc.fault_ref = f.fault_ref))

),

by_text as (

    select fault_ref, min(fault_type) as fault_type
    from rule_matches
    group by fault_ref
    having count(distinct fault_type) = 1

),

typed as (

    select
        f.*,
        c.candidates                                    as candidate_types,
        case when c.n = 1 then c.candidates else t.fault_type end
                                                        as fault_type,
        case
            when c.n = 1 then 'code'
            when t.fault_type is not null then 'text'
            when c.n > 1 then 'ambiguous'
            else 'unknown'
        end                                             as type_method
    from faults f
    left join n_candidates c using (fault_ref)
    left join by_text t using (fault_ref)

),

-- the system is known when the type is, or when all of a shared code's types share one system
candidate_system as (

    select cc.fault_ref, min(ft.system) as system
    from code_candidates cc
    join {{ ref('fault_types') }} ft using (fault_type)
    group by cc.fault_ref
    having count(distinct ft.system) = 1

),

with_taxonomy as (

    select
        t.*,
        coalesce(ft.system, cs.system)                  as system,
        ft.description                                  as fault_description,
        ft.category,
        ft.breakdown_critical,
        ft.passenger_visible
    from typed t
    left join {{ ref('fault_types') }} ft using (fault_type)
    left join candidate_system cs using (fault_ref)

),

log_faults as (

    select *, 'fault_log' as channel from with_taxonomy

),

-- Channel 2. A reported fault is the same as a fault-log fault (rules, no LLM) when:
--   same set; same coach (or either side doesn't say); same fault type, or the same
--   system when either side has no exact type; and the log's raised or closed time is
--   within var('fault_match_hours') of the report's time (a report written when the
--   repair was done points to a fault closed then).
reports as (

    select
        f.*,
        coalesce(f.noticed_at, r.submitted_at)                  as reported_at,
        ft.system
    from {{ ref('stg_intake_faults') }} f
    join {{ ref('stg_intake_reports') }} r using (report_id)
    left join {{ ref('fault_types') }} ft using (fault_type)
    where f.set_id is not null

),

reports_not_in_log as (

    select rp.*
    from reports rp
    where not exists (
        select 1 from log_faults log
        where log.set_id = rp.set_id
          and (rp.coach_position is null or log.coach_position is null
               or rp.coach_position = log.coach_position)
          and (rp.fault_type = log.fault_type
               or ((rp.fault_type is null or log.fault_type is null) and rp.system = log.system))
          and least(abs(epoch(log.raised_at) - epoch(rp.reported_at)),
                    coalesce(abs(epoch(log.closed_at) - epoch(rp.reported_at)), 1e12))
              <= {{ var('fault_match_hours') }} * 3600
    )
    -- a fault reported twice: keep one
    qualify row_number() over (
        partition by set_id, coach_position, fault_type, reported_at order by report_id, record_no) = 1

),

report_faults as (

    select
        rp.report_id || '-' || rp.record_no                     as fault_ref,
        rp.set_id,
        rp.coach_position,
        rp.problem                                              as fault_text,
        rp.reported_at                                          as raised_at,
        ft.default_severity                                     as severity,
        -- fixed in the same message ("found it, fixed it on the spot") -> closed;
        -- otherwise a report doesn't say if it was ever fixed -> unknown
        case when repair.report_id is not null then 'closed' else 'unknown' end
                                                                as status,
        greatest(repair.event_at, rp.reported_at)               as closed_at,  -- never before it was raised
        rp.coach_id,
        rp.fault_type,
        case when rp.fault_type is null then 'unknown' else 'llm' end
                                                                as type_method,
        rp.system,
        ft.description                                          as fault_description,
        ft.category,
        ft.breakdown_critical,
        ft.passenger_visible,
        'intake_report'                                         as channel
    from reports_not_in_log rp
    left join {{ ref('fault_types') }} ft using (fault_type)
    left join {{ ref('stg_intake_maintenance') }} repair
        on repair.report_id = rp.report_id                      -- same message
       and repair.job = 'repair'
       and repair.status = 'completed'
       and (repair.fault_type = rp.fault_type or repair.fault_type is null or rp.fault_type is null)
    qualify row_number() over (partition by rp.report_id, rp.record_no order by repair.record_no) = 1

),

all_faults as (

    select * from log_faults
    union all by name
    select * from report_faults

)

select
    *,
    -- possible repeat: same set, coach and fault type raised again within repeat_days.
    -- Faults without a coach (e.g. pantograph damage) are compared on the set alone.
    fault_type is not null and exists (
        select 1 from all_faults prev
        where prev.set_id = w.set_id
          and prev.coach_id is not distinct from w.coach_id
          and prev.fault_type = w.fault_type
          and prev.raised_at < w.raised_at
          and prev.raised_at >= w.raised_at - interval ({{ var('repeat_days') }}) day
    )                                                   as is_possible_repeat
from all_faults w
