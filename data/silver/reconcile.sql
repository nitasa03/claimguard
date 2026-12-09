-- Reconciliation for the silver build (issue #14).
-- Per table: bronze rows must equal silver rows + quarantined rows, and every
-- silver primary key must appear once (no duplicates left after dedupe).
-- Run: bq query --use_legacy_sql=false --format=pretty < data/silver/reconcile.sql
WITH bronze AS (
  SELECT 'vendors' AS table_name, COUNT(*) AS n FROM claimguard_bronze.vendors UNION ALL
  SELECT 'vehicles', COUNT(*) FROM claimguard_bronze.vehicles UNION ALL
  SELECT 'claimants', COUNT(*) FROM claimguard_bronze.claimants UNION ALL
  SELECT 'policies', COUNT(*) FROM claimguard_bronze.policies UNION ALL
  SELECT 'claims', COUNT(*) FROM claimguard_bronze.claims UNION ALL
  SELECT 'payments', COUNT(*) FROM claimguard_bronze.payments
),
silver AS (
  SELECT 'vendors' AS table_name, COUNT(*) AS n, COUNT(DISTINCT vendor_id) AS ids
  FROM claimguard_silver.vendors UNION ALL
  SELECT 'vehicles', COUNT(*), COUNT(DISTINCT vehicle_id) FROM claimguard_silver.vehicles
  UNION ALL
  SELECT 'claimants', COUNT(*), COUNT(DISTINCT claimant_id) FROM claimguard_silver.claimants
  UNION ALL
  SELECT 'policies', COUNT(*), COUNT(DISTINCT policy_id) FROM claimguard_silver.policies
  UNION ALL
  SELECT 'claims', COUNT(*), COUNT(DISTINCT claim_id) FROM claimguard_silver.claims
  UNION ALL
  SELECT 'payments', COUNT(*), COUNT(DISTINCT payment_id) FROM claimguard_silver.payments
),
quarantine AS (
  SELECT table_name, COUNT(*) AS n FROM claimguard_silver.quarantine GROUP BY table_name
)
SELECT
  b.table_name,
  b.n AS bronze_rows,
  s.n AS silver_rows,
  IFNULL(q.n, 0) AS quarantined_rows,
  b.n = s.n + IFNULL(q.n, 0) AS reconciles,
  s.ids = s.n AS unique_ids
FROM bronze AS b
JOIN silver AS s USING (table_name)
LEFT JOIN quarantine AS q USING (table_name)
ORDER BY b.table_name;
