-- Staging: one clean row per exam task in the planning system.

select
    task_no                                                 as exam_task_ref,
    {{ normalize_set_id('unit') }}                          as set_id,
    case exam when 'A-EXAM' then 'E1' when 'B-EXAM' then 'E2' when 'C-EXAM' then 'E3' end
                                                            as exam_type,
    cast(strptime(raised, '%d-%b-%Y') as date)              as raised_date,
    cast(strptime(due, '%d-%b-%Y') as date)                 as due_date,
    cast(strptime(planned, '%d-%b-%Y') as date)             as planned_date,
    lower(campaign)                                         as campaign,
    critical = 'Y'                                          as is_critical,
    case status
        when 'COMPLETE' then 'completed'
        when 'IN PROGRESS' then 'in_progress'
        when 'CANCELLED' then 'cancelled'
        when 'OPEN' then 'open'
    end                                                     as status,
    cast(try_strptime(nullif(completed, ''), '%d-%b-%Y') as date)
                                                            as completed_date
from {{ source('raw', 'exam_schedule') }}
