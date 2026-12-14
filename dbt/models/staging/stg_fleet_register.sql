-- Staging: the list of sets. Every other table's set_id should be one of these.

select
    {{ normalize_set_id('unit') }}      as set_id,
    cast(cars as integer)               as n_coaches,
    role = 'SPARE'                      as is_spare
from {{ source('raw', 'fleet_register') }}
