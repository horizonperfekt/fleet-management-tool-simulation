-- Unified: delays with station names and cause categories.
-- Not used by the fleet_status mart (delays belong to train services, not sets); kept for later analysis.
-- Fleet-fault delays name the set most of the time; the rest can't be counted
-- against a set from this source alone (see the unmatched check in the yml).

select
    d.*,
    s.location,
    c.cause_category,
    d.cause_code = 'FL'                                 as is_fleet_fault
from {{ ref('stg_delay_log') }} d
left join {{ ref('stations') }} s using (station_code)
left join {{ ref('delay_causes') }} c using (cause_code)
