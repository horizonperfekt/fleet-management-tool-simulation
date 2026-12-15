-- Staging: which set ran which train, plus the plan for the day after the export. The export has one row per train with two
-- unit columns; here it becomes one row per train per set, so it joins on set_id.

with source as (

    select * from {{ source('raw', 'unit_allocation') }}

),

trains as (

    select
        strftime(strptime("date", '%Y-%m-%d'), '%Y%m%d') || '-' || train   as service_id,
        cast(strptime("date", '%Y-%m-%d') as date)                         as service_date,
        train                                                              as train_service,
        strptime("date" || ' ' || dep, '%Y-%m-%d %H:%M')                   as sched_departure,
        origin,
        destination,
        status = 'CANCELLED'                                               as is_cancelled,
        status = 'PLANNED'                                                 as is_planned,
        unit_1,
        unit_2
    from source

)

select * exclude (unit_1, unit_2, unit), {{ normalize_set_id('unit') }} as set_id
from (
    select *, unit_1 as unit, 1 as unit_position from trains
    union all
    select *, unit_2 as unit, 2 as unit_position from trains where nullif(unit_2, '') is not null
)
