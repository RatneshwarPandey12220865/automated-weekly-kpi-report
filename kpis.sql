-- One row per week, with last week's value and the normal range (previous 8 weeks).
WITH o AS (SELECT week, COUNT(*) AS orders, SUM(item_value) AS revenue,
                  SUM(item_value) / COUNT(*) AS avg_order_value FROM orders GROUP BY week),
d AS (SELECT week, 100.0 * AVG(date(delivered_at) > date(promised_at)) AS late_pct,
             AVG(julianday(delivered_at) - julianday(purchased_at)) AS delivery_days
      FROM deliveries GROUP BY week),
r AS (SELECT week, AVG(review_score) AS avg_review,
             100.0 * AVG(review_score <= 2) AS bad_review_pct FROM reviews GROUP BY week),
long AS (
    SELECT week, 'orders' AS kpi, orders AS value FROM o
    UNION ALL SELECT week, 'revenue', revenue FROM o
    UNION ALL SELECT week, 'avg_order_value', avg_order_value FROM o
    UNION ALL SELECT week, 'late_pct', late_pct FROM d
    UNION ALL SELECT week, 'delivery_days', delivery_days FROM d
    UNION ALL SELECT week, 'avg_review', avg_review FROM r
    UNION ALL SELECT week, 'bad_review_pct', bad_review_pct FROM r
)
SELECT week, kpi, value,
       LAG(value) OVER w AS last_week,
       AVG(value) OVER prev8 AS normal,
       COUNT(value) OVER prev8 AS weeks_of_history,
       -- standard deviation from sums, because SQLite has no STDDEV
       SQRT(MAX(0, AVG(value * value) OVER prev8 - AVG(value) OVER prev8 * AVG(value) OVER prev8)) AS spread
FROM long
WINDOW w AS (PARTITION BY kpi ORDER BY week),
       prev8 AS (PARTITION BY kpi ORDER BY week ROWS BETWEEN 8 PRECEDING AND 1 PRECEDING)
ORDER BY week, kpi;
