-- Staging: one clean row per delay in the performance team's log.
-- Station and cause codes stay codes here; int_delays turns them into names.

select
    incident                                                as delay_ref,
    strptime("date", '%Y-%m-%dT%H:%M')                      as sched_departure,
    train                                                   as train_service,
    -- the timetable's id for this run, e.g. 20260601-T012 (same form the intake reports will use)
    strftime(strptime("date", '%Y-%m-%dT%H:%M'), '%Y%m%d') || '-' || train
                                                            as service_id,
    location                                                as station_code,
    cast(minutes as integer)                                as delay_minutes,
    cause_code,
    {{ normalize_set_id('unit') }}                          as set_id
from {{ source('raw', 'delay_log') }}
