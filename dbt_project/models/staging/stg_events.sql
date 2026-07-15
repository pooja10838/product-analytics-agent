select
    event_id,
    user_id,
    event_name,
    event_timestamp,
    date_trunc('day', event_timestamp) as event_date,
    date_trunc('week', event_timestamp) as event_week,
    json_extract_string(properties, '$.feature') as feature,
    json_extract_string(properties, '$.step') as onboarding_step
from {{ source('raw', 'raw_events') }}
