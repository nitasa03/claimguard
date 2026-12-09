-- PII check for the silver build (issue #14).
-- Proves that no raw PII value (contract pii: true) appears in silver or in quarantine.
-- Each check joins silver to bronze on the record's ID and counts failing rows:
--   a hashed column still equal to its raw value (as-is or normalized), or not a
--   64-character hex hash; a birth date not cut to 1 January; a quarantined
--   raw_record that still contains a raw PII value.
-- Expected: failing_rows = 0 on every line.
-- Run: bq query --use_legacy_sql=false --format=pretty < data/silver/pii_check.sql
WITH c AS (
  SELECT s.*, b.full_name AS r_name, b.phone AS r_phone, b.email AS r_email,
         b.street_address AS r_street, b.postal_code AS r_postal
  FROM claimguard_silver.claimants AS s
  JOIN claimguard_bronze.claimants AS b USING (claimant_id)
),
v AS (
  SELECT s.vin, b.vin AS r_vin
  FROM claimguard_silver.vehicles AS s
  JOIN claimguard_bronze.vehicles AS b USING (vehicle_id)
),
q AS (
  SELECT q.raw_record, [b.full_name, b.date_of_birth, b.phone, b.email,
                        b.street_address, b.postal_code] AS raw_values
  FROM claimguard_silver.quarantine AS q
  JOIN claimguard_bronze.claimants AS b
    ON q.table_name = 'claimants' AND q.record_id = b.claimant_id
  UNION ALL
  SELECT q.raw_record, [b.vin]
  FROM claimguard_silver.quarantine AS q
  JOIN claimguard_bronze.vehicles AS b
    ON q.table_name = 'vehicles' AND q.record_id = b.vehicle_id
)
SELECT 'claimants.full_name' AS check_name, COUNT(*) AS rows_checked,
       COUNTIF(full_name IN (r_name, TRIM(r_name))
               OR NOT REGEXP_CONTAINS(full_name, r'^[0-9a-f]{64}$')) AS failing_rows
FROM c
UNION ALL
SELECT 'claimants.date_of_birth', COUNT(*),
       COUNTIF(EXTRACT(DAYOFYEAR FROM date_of_birth) != 1)
FROM c
UNION ALL
SELECT 'claimants.phone', COUNT(*),
       COUNTIF(phone IN (r_phone, REGEXP_REPLACE(r_phone, r'\D', ''))
               OR NOT REGEXP_CONTAINS(phone, r'^[0-9a-f]{64}$'))
FROM c
UNION ALL
SELECT 'claimants.email', COUNT(*),
       COUNTIF(email IN (r_email, LOWER(TRIM(r_email)))
               OR NOT REGEXP_CONTAINS(email, r'^[0-9a-f]{64}$'))
FROM c
UNION ALL
SELECT 'claimants.street_address', COUNT(*),
       COUNTIF(street_address IN (r_street, UPPER(TRIM(r_street)))
               OR NOT REGEXP_CONTAINS(street_address, r'^[0-9a-f]{64}$'))
FROM c
UNION ALL
SELECT 'claimants.postal_code', COUNT(*),
       COUNTIF(postal_code IN (r_postal, REPLACE(r_postal, ' ', ''))
               OR NOT REGEXP_CONTAINS(postal_code, r'^[0-9a-f]{64}$'))
FROM c
UNION ALL
SELECT 'claimants.address_key', COUNT(*),
       COUNTIF(NOT REGEXP_CONTAINS(address_key, r'^[0-9a-f]{64}$'))
FROM c
UNION ALL
SELECT 'vehicles.vin', COUNT(*),
       COUNTIF(vin IN (r_vin, UPPER(r_vin)) OR NOT REGEXP_CONTAINS(vin, r'^[0-9a-f]{64}$'))
FROM v
UNION ALL
SELECT 'quarantine.raw_record', COUNT(*),
       COUNTIF(EXISTS (SELECT 1 FROM UNNEST(raw_values) AS r
                       WHERE r IS NOT NULL AND STRPOS(raw_record, r) > 0))
FROM q;
