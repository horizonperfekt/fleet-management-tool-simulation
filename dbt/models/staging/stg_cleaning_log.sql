-- Staging: one clean row per job on the cleaning contractor's sheet.

select
    job                                                             as cleaning_ref,
    {{ normalize_set_id('unit') }}                                  as set_id,
    case clean when 'ROUTINE' then 'routine' when 'DEEP CLEAN' then 'deep' end
                                                                    as clean_type,
    strptime("date" || ' ' || "start", '%d/%m/%Y %H:%M')            as started_at,
    -- finish time is on the same sheet row; a clean that runs past midnight finishes the next day
    case when nullif(finish, '') is not null then
        strptime("date" || ' ' || finish, '%d/%m/%Y %H:%M')
        + case when finish < "start" then interval 1 day else interval 0 day end
    end                                                             as finished_at,
    try_cast(regexp_extract(score, '^(\d+)/10$', 1) as integer)     as score
from {{ source('raw', 'cleaning_log') }}
