with users as (
    select user_id, signup_week from {{ ref('stg_users') }}
),

activity as (
    select user_id, event_week
    from {{ ref('stg_events') }}
    where event_name = 'feature_used'
    group by 1, 2
),

cohort_activity as (
    select
        u.user_id,
        u.signup_week,
        a.event_week,
        date_diff('week', u.signup_week, a.event_week) as weeks_since_signup
    from users u
    join activity a on u.user_id = a.user_id
    where a.event_week >= u.signup_week
),

cohort_sizes as (
    select signup_week, count(distinct user_id) as cohort_size
    from users
    group by 1
)

select
    ca.signup_week,
    ca.weeks_since_signup,
    cs.cohort_size,
    count(distinct ca.user_id) as active_users,
    round(count(distinct ca.user_id) * 100.0 / cs.cohort_size, 1) as retention_pct
from cohort_activity ca
join cohort_sizes cs on ca.signup_week = cs.signup_week
group by 1, 2, 3
order by 1, 2
