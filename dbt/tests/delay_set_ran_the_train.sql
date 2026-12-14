-- A delay that names a set must name one of the two sets that ran that train.
select d.delay_ref, d.service_id, d.set_id
from {{ ref('stg_delay_log') }} d
where d.set_id is not null
  and not exists (
      select 1 from {{ ref('stg_unit_allocation') }} a
      where a.service_id = d.service_id and a.set_id = d.set_id)
