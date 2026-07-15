select
    user_id,
    signup_date,
    date_trunc('week', signup_date) as signup_week,
    plan,
    acquisition_channel,
    country
from {{ source('raw', 'raw_users') }}
