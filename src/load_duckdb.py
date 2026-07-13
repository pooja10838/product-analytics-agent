"""
Loads data/users.csv and data/events.csv into a DuckDB database file
(data/product_analytics.duckdb). This file becomes the source dbt reads from.
"""

import duckdb

DB_PATH = "data/product_analytics.duckdb"


def main():
    con = duckdb.connect(DB_PATH)

    con.execute("DROP TABLE IF EXISTS raw_users")
    con.execute("DROP TABLE IF EXISTS raw_events")

    con.execute(
        """
        CREATE TABLE raw_users AS
        SELECT
            user_id,
            CAST(signup_date AS DATE) AS signup_date,
            plan,
            acquisition_channel,
            country
        FROM read_csv_auto('data/users.csv')
        """
    )

    con.execute(
        """
        CREATE TABLE raw_events AS
        SELECT
            event_id,
            user_id,
            event_name,
            CAST(event_timestamp AS TIMESTAMP) AS event_timestamp,
            properties
        FROM read_csv_auto('data/events.csv')
        """
    )

    users_count = con.execute("SELECT COUNT(*) FROM raw_users").fetchone()[0]
    events_count = con.execute("SELECT COUNT(*) FROM raw_events").fetchone()[0]
    print(f"Loaded {users_count} users, {events_count} events into {DB_PATH}")

    # Sanity check: prove the injected anomaly is visible in raw data before
    # any semantic layer or agent is built on top of it. Weekly 'collaborate'
    # feature usage rate among the May-2026+ cohort should visibly collapse
    # the week of 2026-06-15.
    print("\n--- Ground-truth check: weekly 'collaborate' usage rate, May+ cohort ---")
    result = con.execute(
        """
        WITH cohort_users AS (
            SELECT user_id FROM raw_users WHERE signup_date >= DATE '2026-05-01'
        ),
        weekly_active AS (
            SELECT
                date_trunc('week', event_timestamp) AS week,
                user_id
            FROM raw_events
            WHERE user_id IN (SELECT user_id FROM cohort_users)
              AND event_name = 'feature_used'
            GROUP BY 1, 2
        ),
        weekly_collab AS (
            SELECT
                date_trunc('week', event_timestamp) AS week,
                user_id
            FROM raw_events
            WHERE user_id IN (SELECT user_id FROM cohort_users)
              AND event_name = 'feature_used'
              AND properties LIKE '%collaborate%'
            GROUP BY 1, 2
        )
        SELECT
            wa.week,
            COUNT(DISTINCT wa.user_id) AS active_users,
            COUNT(DISTINCT wc.user_id) AS collab_users,
            ROUND(COUNT(DISTINCT wc.user_id) * 100.0 / COUNT(DISTINCT wa.user_id), 1) AS collab_rate_pct
        FROM weekly_active wa
        LEFT JOIN weekly_collab wc ON wa.week = wc.week AND wa.user_id = wc.user_id
        GROUP BY 1
        ORDER BY 1
        """
    ).fetchdf()
    print(result.to_string(index=False))

    con.close()


if __name__ == "__main__":
    main()
