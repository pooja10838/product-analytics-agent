with users as (
    select user_id, signup_week from {{ ref('stg_users') }}
),

weekly_active as (
    select user_id, event_week
    from {{ ref('stg_events') }}
    where event_name = 'feature_used'
    group by 1, 2
),

weekly_feature as (
    select user_id, event_week, feature
    from {{ ref('stg_events') }}
    where event_name = 'feature_used'
      and feature is not null
    group by 1, 2, 3
),

base as (
    select wa.user_id, wa.event_week, u.signup_week
    from weekly_active wa
    join users u on wa.user_id = u.user_id
),

denom as (
    select signup_week, event_week as activity_week, count(distinct user_id) as active_users
    from base
    group by 1, 2
),

feature_counts as (
    select b.signup_week, b.event_week as activity_week, wf.feature, count(distinct wf.user_id) as feature_users
    from base b
    join weekly_feature wf
        on wf.user_id = b.user_id and wf.event_week = b.event_week
    group by 1, 2, 3
)

select
    d.signup_week,
    d.activity_week,
    fc.feature,
    d.active_users,
    fc.feature_users,
    round(fc.feature_users * 100.0 / d.active_users, 1) as adoption_rate_pct
from denom d
join feature_counts fc
    on d.signup_week = fc.signup_week and d.activity_week = fc.activity_week
order by 1, 2, 3
