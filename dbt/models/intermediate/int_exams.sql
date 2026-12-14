-- Unified: exam tasks with their exam type rules, and whether each is overdue.
-- Overdue = the latest exam of a type for a set (by due date), not completed,
-- and past its due date + tolerance on the as_of day.

with exams as (

    select
        e.*,
        x.description                                   as exam_description,
        x.tolerance_days,
        e.due_date + cast(x.tolerance_days as integer)  as due_date_latest
    from {{ ref('stg_exam_schedule') }} e
    left join {{ ref('exam_types') }} x using (exam_type)

),

ranked as (

    select
        *,
        row_number() over (partition by set_id, exam_type order by due_date desc, exam_task_ref desc) = 1
                                                        as is_latest
    from exams

)

select
    *,
    is_latest
        and status != 'completed'
        and due_date_latest < cast('{{ var("as_of") }}' as date)
                                                        as is_overdue
from ranked
