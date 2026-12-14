-- Staging: the fault system's list of legacy codes.

select
    code            as legacy_code,
    description     as code_description
from {{ source('raw', 'fault_codes') }}
