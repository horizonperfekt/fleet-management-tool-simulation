-- Staging: one clean row per fault-log entry. Same rows as the export, but with
-- the warehouse's names, types and id formats. No joins, no business logic yet.

with source as (

    select * from {{ source('raw', 'fault_log') }}

),

cleaned as (

    select
        fault_ref,
        {{ normalize_set_id('unit') }}                          as set_id,
        try_cast(nullif(trim(car), '') as integer)              as coach_position,
        fault_code                                              as legacy_code,
        description                                             as fault_text,
        strptime(raised, '%d/%m/%Y %H:%M')                      as raised_at,
        case priority when 'P1' then 3 when 'P2' then 2 when 'P3' then 1 end
                                                                as severity,
        case status
            when 'OPEN' then 'open'
            when 'IN WORK' then 'in_repair'
            when 'CLOSED' then 'closed'
        end                                                     as status,
        try_strptime(nullif(closed, ''), '%d/%m/%Y %H:%M')      as closed_at

    from source

)

select
    *,
    {{ coach_id('set_id', 'coach_position') }}                  as coach_id
from cleaned
