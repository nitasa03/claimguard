-- Silver build for claims_world contract v1.0.1 (issue #14).
-- Reads claimguard_bronze (all STRING), writes typed, checked, deduplicated tables
-- to claimguard_silver, and every rejected row to claimguard_silver.quarantine.
-- Same rules as data/validation/validate.py. Parents are built before children,
-- so foreign keys are checked against the parent's silver (valid) rows.
-- Per table: bronze rows = silver rows + quarantined rows (see reconcile.sql).
-- Run (the PII key comes from the environment, never from the repo):
--   bq query --use_legacy_sql=false \
--     --parameter="pepper:STRING:$CLAIMGUARD_PII_PEPPER" < data/silver/build_silver.sql
--
-- Notes:
-- * Duplicate primary keys: the row from the newest file wins (path sorts by
--   ingest_date); the others go to quarantine as 'duplicate primary key'.
--   validate.py keeps the first row instead; this only matters for duplicates.
-- * SAFE_ functions are used everywhere: BigQuery does not promise the order in
--   which it evaluates conditions, so a bad value must return NULL, not fail the run.
-- * PII (contract pii: true) never reaches silver in clear text. Matching columns
--   are replaced by a keyed hash: SHA-256 of a secret key (@pepper) plus the
--   normalized value. Equal values give equal hashes, so ring links still work,
--   but values cannot be looked up without the key. date_of_birth keeps only the
--   year (1 January). Quarantine raw_record holds hashes in place of PII too.
--   Proof query: data/silver/pii_check.sql.
-- * Tables are rebuilt one by one. If the run fails midway, re-run the whole
--   script; it gives the same result every time.

DECLARE pepper STRING DEFAULT @pepper;
ASSERT LENGTH(pepper) >= 32 AS 'PII key (@pepper) missing or shorter than 32 characters';

-- ---------------------------------------------------------------------------------
-- Helpers: TRUE when a text value can be read as the contract type.
-- ---------------------------------------------------------------------------------
CREATE TEMP FUNCTION is_int(x STRING) AS (SAFE_CAST(x AS INT64) IS NOT NULL);
CREATE TEMP FUNCTION is_date(x STRING) AS (
  LENGTH(x) = 10 AND SAFE.PARSE_DATE('%Y-%m-%d', x) IS NOT NULL);
CREATE TEMP FUNCTION is_ts(x STRING) AS (
  ENDS_WITH(x, 'Z') AND SAFE_CAST(x AS TIMESTAMP) IS NOT NULL);
-- decimal(p,s): plain number, at most s decimals and p significant digits.
CREATE TEMP FUNCTION is_dec(x STRING, p INT64, s INT64) AS (
  REGEXP_CONTAINS(x, r'^[+-]?(\d+\.?\d*|\.\d+)$')
  AND LENGTH(IFNULL(REGEXP_EXTRACT(x, r'\.(\d*)$'), '')) <= s
  AND LENGTH(LTRIM(REGEXP_REPLACE(x, r'\D', ''), '0')) <= p);
CREATE TEMP FUNCTION is_bool(x STRING) AS (x IN ('true', 'false'));
-- Keyed hash for PII: 64 hex characters; NULL stays NULL.
CREATE TEMP FUNCTION pii_hash(v STRING, k STRING) AS (TO_HEX(SHA256(CONCAT(k, '|', v))));
CREATE TEMP FUNCTION ingest_day(f STRING) AS (
  SAFE.PARSE_DATE('%Y-%m-%d', REGEXP_EXTRACT(f, r'ingest_date=(\d{4}-\d{2}-\d{2})')));

-- ---------------------------------------------------------------------------------
-- Quarantine: one table for all rejected rows, rebuilt on every run.
-- ---------------------------------------------------------------------------------
CREATE OR REPLACE TABLE claimguard_silver.quarantine (
  table_name STRING, record_id STRING, reasons STRING,
  source_file STRING, ingest_date DATE, raw_record STRING, quarantined_at TIMESTAMP)
OPTIONS (labels = [('environment', 'dev'), ('cost_center', 'platform'),
                   ('team', 'engineering'), ('application', 'claimguard')]);

-- =================================================================================
-- 1. vendors (no parents)
-- =================================================================================
CREATE TEMP TABLE chk_vendors AS
SELECT
  b.*, b._FILE_NAME AS source_file, TO_JSON_STRING(b) AS raw_record,
  ARRAY_TO_STRING([
    IF(vendor_id IS NULL, 'vendor_id: null', NULL),
    IF(NOT REGEXP_CONTAINS(vendor_id, r'^VND-[0-9]{6}$'), 'vendor_id: pattern', NULL),
    IF(vendor_type IS NULL, 'vendor_type: null', NULL),
    IF(vendor_type NOT IN ('tow', 'repair_shop', 'clinic'), 'vendor_type: allowed', NULL),
    IF(vendor_name IS NULL, 'vendor_name: null', NULL),
    IF(street_address IS NULL, 'street_address: null', NULL),
    IF(city IS NULL, 'city: null', NULL)
  ], '; ') AS reasons
FROM claimguard_bronze.vendors AS b;

CREATE OR REPLACE TABLE claimguard_silver.vendors
OPTIONS (labels = [('environment', 'dev'), ('cost_center', 'platform'),
                   ('team', 'engineering'), ('application', 'claimguard')]) AS
SELECT
  vendor_id, vendor_type, vendor_name,
  NULLIF(REGEXP_REPLACE(phone, r'\D', ''), '') AS phone,   -- digits only, for matching
  street_address, city,
  source_file, ingest_day(source_file) AS ingest_date
FROM chk_vendors
WHERE reasons = ''
QUALIFY ROW_NUMBER() OVER (PARTITION BY vendor_id
                           ORDER BY source_file DESC, raw_record) = 1;

-- =================================================================================
-- 2. vehicles (no parents)
-- =================================================================================
CREATE TEMP TABLE chk_vehicles AS
SELECT
  b.*, b._FILE_NAME AS source_file, TO_JSON_STRING(STRUCT(
    b.vehicle_id AS vehicle_id, pii_hash(b.vin, pepper) AS vin, b.make AS make,
    b.model AS model, b.model_year AS model_year)) AS raw_record,
  ARRAY_TO_STRING([
    IF(vehicle_id IS NULL, 'vehicle_id: null', NULL),
    IF(NOT REGEXP_CONTAINS(vehicle_id, r'^VEH-[0-9]{8}$'), 'vehicle_id: pattern', NULL),
    IF(vin IS NULL, 'vin: null', NULL),
    IF(NOT REGEXP_CONTAINS(vin, r'^[A-HJ-NPR-Z0-9]{17}$'), 'vin: pattern', NULL),
    IF(make IS NULL, 'make: null', NULL),
    IF(model IS NULL, 'model: null', NULL),
    IF(model_year IS NULL, 'model_year: null', NULL),
    IF(NOT is_int(model_year), 'model_year: type', NULL),
    IF(SAFE_CAST(model_year AS INT64) NOT BETWEEN 1990 AND 2027, 'model_year: range', NULL)
  ], '; ') AS reasons
FROM claimguard_bronze.vehicles AS b;

CREATE OR REPLACE TABLE claimguard_silver.vehicles
OPTIONS (labels = [('environment', 'dev'), ('cost_center', 'platform'),
                   ('team', 'engineering'), ('application', 'claimguard')]) AS
SELECT
  vehicle_id,
  pii_hash(UPPER(vin), pepper) AS vin,                     -- PII: keyed hash
  make, model, SAFE_CAST(model_year AS INT64) AS model_year,
  source_file, ingest_day(source_file) AS ingest_date
FROM chk_vehicles
WHERE reasons = ''
QUALIFY ROW_NUMBER() OVER (PARTITION BY vehicle_id
                           ORDER BY source_file DESC, raw_record) = 1;

-- =================================================================================
-- 3. claimants (no parents)
-- =================================================================================
CREATE TEMP TABLE chk_claimants AS
SELECT
  b.*, b._FILE_NAME AS source_file, TO_JSON_STRING(STRUCT(
    b.claimant_id AS claimant_id, pii_hash(b.full_name, pepper) AS full_name,
    pii_hash(b.date_of_birth, pepper) AS date_of_birth, pii_hash(b.phone, pepper) AS phone,
    pii_hash(b.email, pepper) AS email, pii_hash(b.street_address, pepper) AS street_address,
    b.city AS city, pii_hash(b.postal_code, pepper) AS postal_code)) AS raw_record,
  ARRAY_TO_STRING([
    IF(claimant_id IS NULL, 'claimant_id: null', NULL),
    IF(NOT REGEXP_CONTAINS(claimant_id, r'^CLT-[0-9]{8}$'), 'claimant_id: pattern', NULL),
    IF(full_name IS NULL, 'full_name: null', NULL),
    IF(date_of_birth IS NULL, 'date_of_birth: null', NULL),
    IF(NOT is_date(date_of_birth), 'date_of_birth: type', NULL),
    IF(NOT REGEXP_CONTAINS(REGEXP_REPLACE(phone, r'\D', ''), r'^[0-9]{10}$'),
       'phone: pattern', NULL),
    IF(street_address IS NULL, 'street_address: null', NULL),
    IF(city IS NULL, 'city: null', NULL),
    IF(postal_code IS NULL, 'postal_code: null', NULL),
    IF(NOT REGEXP_CONTAINS(postal_code, r'^[A-Z][0-9][A-Z] ?[0-9][A-Z][0-9]$'),
       'postal_code: pattern', NULL)
  ], '; ') AS reasons
FROM claimguard_bronze.claimants AS b;

CREATE OR REPLACE TABLE claimguard_silver.claimants
OPTIONS (labels = [('environment', 'dev'), ('cost_center', 'platform'),
                   ('team', 'engineering'), ('application', 'claimguard')]) AS
SELECT
  claimant_id,
  -- PII: normalize first (so equal values match), then keyed hash.
  pii_hash(TRIM(full_name), pepper) AS full_name,
  DATE_TRUNC(SAFE.PARSE_DATE('%Y-%m-%d', date_of_birth), YEAR) AS date_of_birth,  -- year only
  pii_hash(NULLIF(REGEXP_REPLACE(phone, r'\D', ''), ''), pepper) AS phone,
  pii_hash(NULLIF(LOWER(TRIM(email)), ''), pepper) AS email,
  pii_hash(UPPER(TRIM(street_address)), pepper) AS street_address,
  city,
  pii_hash(REPLACE(postal_code, ' ', ''), pepper) AS postal_code,
  LEFT(postal_code, 3) AS postal_fsa,                      -- area only (first 3 characters)
  pii_hash(CONCAT(UPPER(TRIM(street_address)), '|', UPPER(TRIM(city)), '|',
                  REPLACE(postal_code, ' ', '')), pepper) AS address_key,  -- for ring links
  source_file, ingest_day(source_file) AS ingest_date
FROM chk_claimants
WHERE reasons = ''
QUALIFY ROW_NUMBER() OVER (PARTITION BY claimant_id
                           ORDER BY source_file DESC, raw_record) = 1;

-- =================================================================================
-- 4. policies (parents: claimants, vehicles)
-- =================================================================================
CREATE TEMP TABLE chk_policies AS
SELECT
  b.*, b._FILE_NAME AS source_file, TO_JSON_STRING(b) AS raw_record,
  ARRAY_TO_STRING([
    IF(b.policy_id IS NULL, 'policy_id: null', NULL),
    IF(NOT REGEXP_CONTAINS(b.policy_id, r'^POL-[0-9]{8}$'), 'policy_id: pattern', NULL),
    IF(b.claimant_id IS NULL, 'claimant_id: null', NULL),
    IF(b.claimant_id IS NOT NULL AND c.claimant_id IS NULL, 'claimant_id: fk', NULL),
    IF(b.vehicle_id IS NULL, 'vehicle_id: null', NULL),
    IF(b.vehicle_id IS NOT NULL AND v.vehicle_id IS NULL, 'vehicle_id: fk', NULL),
    IF(b.policy_start_date IS NULL, 'policy_start_date: null', NULL),
    IF(NOT is_date(b.policy_start_date), 'policy_start_date: type', NULL),
    IF(b.policy_end_date IS NULL, 'policy_end_date: null', NULL),
    IF(NOT is_date(b.policy_end_date), 'policy_end_date: type', NULL),
    IF(SAFE.PARSE_DATE('%Y-%m-%d', b.policy_end_date)
         <= SAFE.PARSE_DATE('%Y-%m-%d', b.policy_start_date),
       'policy_end_date: compare', NULL),
    IF(b.coverage_type IS NULL, 'coverage_type: null', NULL),
    IF(b.coverage_type NOT IN ('liability', 'collision', 'comprehensive'),
       'coverage_type: allowed', NULL),
    IF(b.annual_premium IS NULL, 'annual_premium: null', NULL),
    IF(NOT is_dec(b.annual_premium, 10, 2), 'annual_premium: type', NULL),
    IF(is_dec(b.annual_premium, 10, 2) AND SAFE_CAST(b.annual_premium AS NUMERIC) < 0,
       'annual_premium: compare', NULL)
  ], '; ') AS reasons
FROM claimguard_bronze.policies AS b
LEFT JOIN claimguard_silver.claimants AS c ON c.claimant_id = b.claimant_id
LEFT JOIN claimguard_silver.vehicles AS v ON v.vehicle_id = b.vehicle_id;

CREATE OR REPLACE TABLE claimguard_silver.policies
OPTIONS (labels = [('environment', 'dev'), ('cost_center', 'platform'),
                   ('team', 'engineering'), ('application', 'claimguard')]) AS
SELECT
  policy_id, claimant_id, vehicle_id,
  SAFE.PARSE_DATE('%Y-%m-%d', policy_start_date) AS policy_start_date,
  SAFE.PARSE_DATE('%Y-%m-%d', policy_end_date) AS policy_end_date,
  coverage_type, SAFE_CAST(annual_premium AS NUMERIC) AS annual_premium,
  source_file, ingest_day(source_file) AS ingest_date
FROM chk_policies
WHERE reasons = ''
QUALIFY ROW_NUMBER() OVER (PARTITION BY policy_id
                           ORDER BY source_file DESC, raw_record) = 1;

-- =================================================================================
-- 5. claims (parents: policies, claimants, vehicles, vendors)
-- =================================================================================
CREATE TEMP TABLE chk_claims AS
SELECT
  b.*, b._FILE_NAME AS source_file, TO_JSON_STRING(b) AS raw_record,
  ARRAY_TO_STRING([
    IF(b.claim_id IS NULL, 'claim_id: null', NULL),
    IF(NOT REGEXP_CONTAINS(b.claim_id, r'^CLM-[0-9]{9}$'), 'claim_id: pattern', NULL),
    IF(b.policy_id IS NULL, 'policy_id: null', NULL),
    IF(b.policy_id IS NOT NULL AND p.policy_id IS NULL, 'policy_id: fk', NULL),
    IF(b.claimant_id IS NULL, 'claimant_id: null', NULL),
    IF(b.claimant_id IS NOT NULL AND c.claimant_id IS NULL, 'claimant_id: fk', NULL),
    IF(b.vehicle_id IS NULL, 'vehicle_id: null', NULL),
    IF(b.vehicle_id IS NOT NULL AND v.vehicle_id IS NULL, 'vehicle_id: fk', NULL),
    IF(b.loss_datetime IS NULL, 'loss_datetime: null', NULL),
    IF(NOT is_ts(b.loss_datetime), 'loss_datetime: type', NULL),
    IF(DATE(SAFE_CAST(b.loss_datetime AS TIMESTAMP))
         NOT BETWEEN p.policy_start_date AND p.policy_end_date,
       'loss_datetime: policy_period', NULL),
    IF(b.report_datetime IS NULL, 'report_datetime: null', NULL),
    IF(NOT is_ts(b.report_datetime), 'report_datetime: type', NULL),
    IF(SAFE_CAST(b.report_datetime AS TIMESTAMP) < SAFE_CAST(b.loss_datetime AS TIMESTAMP),
       'report_datetime: compare', NULL),
    IF(b.loss_city IS NULL, 'loss_city: null', NULL),
    IF(b.claim_type IS NULL, 'claim_type: null', NULL),
    IF(b.claim_type NOT IN ('collision', 'theft', 'glass', 'injury'), 'claim_type: allowed', NULL),
    IF(b.claimed_amount IS NULL, 'claimed_amount: null', NULL),
    IF(NOT is_dec(b.claimed_amount, 12, 2), 'claimed_amount: type', NULL),
    IF(is_dec(b.claimed_amount, 12, 2) AND SAFE_CAST(b.claimed_amount AS NUMERIC) < 0,
       'claimed_amount: compare', NULL),
    IF(b.tow_vendor_id IS NOT NULL AND tow.vendor_id IS NULL, 'tow_vendor_id: fk', NULL),
    IF(tow.vendor_type != 'tow', 'tow_vendor_id: vendor type', NULL),
    IF(b.repair_vendor_id IS NOT NULL AND rep.vendor_id IS NULL, 'repair_vendor_id: fk', NULL),
    IF(rep.vendor_type != 'repair_shop', 'repair_vendor_id: vendor type', NULL),
    IF(b.clinic_vendor_id IS NOT NULL AND cli.vendor_id IS NULL, 'clinic_vendor_id: fk', NULL),
    IF(cli.vendor_type != 'clinic', 'clinic_vendor_id: vendor type', NULL),
    IF(b.police_report IS NULL, 'police_report: null', NULL),
    IF(NOT is_bool(b.police_report), 'police_report: type', NULL),
    IF(b.status IS NULL, 'status: null', NULL),
    IF(b.status NOT IN ('open', 'closed_paid', 'closed_denied'), 'status: allowed', NULL),
    IF(NOT is_bool(b.fraud_label), 'fraud_label: type', NULL)
  ], '; ') AS reasons
FROM claimguard_bronze.claims AS b
LEFT JOIN claimguard_silver.policies AS p ON p.policy_id = b.policy_id
LEFT JOIN claimguard_silver.claimants AS c ON c.claimant_id = b.claimant_id
LEFT JOIN claimguard_silver.vehicles AS v ON v.vehicle_id = b.vehicle_id
LEFT JOIN claimguard_silver.vendors AS tow ON tow.vendor_id = b.tow_vendor_id
LEFT JOIN claimguard_silver.vendors AS rep ON rep.vendor_id = b.repair_vendor_id
LEFT JOIN claimguard_silver.vendors AS cli ON cli.vendor_id = b.clinic_vendor_id;

CREATE OR REPLACE TABLE claimguard_silver.claims
OPTIONS (labels = [('environment', 'dev'), ('cost_center', 'platform'),
                   ('team', 'engineering'), ('application', 'claimguard')]) AS
SELECT
  claim_id, policy_id, claimant_id, vehicle_id,
  SAFE_CAST(loss_datetime AS TIMESTAMP) AS loss_datetime,
  SAFE_CAST(report_datetime AS TIMESTAMP) AS report_datetime,
  loss_city, claim_type, SAFE_CAST(claimed_amount AS NUMERIC) AS claimed_amount,
  tow_vendor_id, repair_vendor_id, clinic_vendor_id,
  police_report = 'true' AS police_report,
  status,                              -- known_at_scoring: false (never a model feature)
  fraud_label = 'true' AS fraud_label, -- known_at_scoring: false; NULL = not investigated
  source_file, ingest_day(source_file) AS ingest_date
FROM chk_claims
WHERE reasons = ''
QUALIFY ROW_NUMBER() OVER (PARTITION BY claim_id
                           ORDER BY source_file DESC, raw_record) = 1;

-- =================================================================================
-- 6. payments (parents: claims, vendors)
-- =================================================================================
CREATE TEMP TABLE chk_payments AS
SELECT
  b.*, b._FILE_NAME AS source_file, TO_JSON_STRING(b) AS raw_record,
  ARRAY_TO_STRING([
    IF(b.payment_id IS NULL, 'payment_id: null', NULL),
    IF(NOT REGEXP_CONTAINS(b.payment_id, r'^PAY-[0-9]{9}$'), 'payment_id: pattern', NULL),
    IF(b.claim_id IS NULL, 'claim_id: null', NULL),
    IF(b.claim_id IS NOT NULL AND cl.claim_id IS NULL, 'claim_id: fk', NULL),
    IF(b.payee_vendor_id IS NOT NULL AND ve.vendor_id IS NULL, 'payee_vendor_id: fk', NULL),
    IF(b.paid_amount IS NULL, 'paid_amount: null', NULL),
    IF(NOT is_dec(b.paid_amount, 12, 2), 'paid_amount: type', NULL),
    IF(is_dec(b.paid_amount, 12, 2) AND SAFE_CAST(b.paid_amount AS NUMERIC) <= 0,
       'paid_amount: compare', NULL),
    IF(b.paid_date IS NULL, 'paid_date: null', NULL),
    IF(NOT is_date(b.paid_date), 'paid_date: type', NULL),
    IF(SAFE.PARSE_DATE('%Y-%m-%d', b.paid_date) < DATE(cl.report_datetime),
       'paid_date: compare', NULL)
  ], '; ') AS reasons
FROM claimguard_bronze.payments AS b
LEFT JOIN claimguard_silver.claims AS cl ON cl.claim_id = b.claim_id
LEFT JOIN claimguard_silver.vendors AS ve ON ve.vendor_id = b.payee_vendor_id;

CREATE OR REPLACE TABLE claimguard_silver.payments
OPTIONS (labels = [('environment', 'dev'), ('cost_center', 'platform'),
                   ('team', 'engineering'), ('application', 'claimguard')]) AS
SELECT
  payment_id, claim_id, payee_vendor_id,
  SAFE_CAST(paid_amount AS NUMERIC) AS paid_amount,
  SAFE.PARSE_DATE('%Y-%m-%d', paid_date) AS paid_date,
  source_file, ingest_day(source_file) AS ingest_date
FROM chk_payments
WHERE reasons = ''
QUALIFY ROW_NUMBER() OVER (PARTITION BY payment_id
                           ORDER BY source_file DESC, raw_record) = 1;

-- =================================================================================
-- Quarantine: failed rows, plus valid rows that lost the duplicate-key tie-break.
-- =================================================================================
INSERT INTO claimguard_silver.quarantine
WITH q AS (
  SELECT 'vendors' AS table_name, vendor_id AS record_id, reasons, source_file, raw_record,
         ROW_NUMBER() OVER (PARTITION BY IF(reasons = '', vendor_id, NULL)
                            ORDER BY source_file DESC, raw_record) AS rn
  FROM chk_vendors
  UNION ALL
  SELECT 'vehicles', vehicle_id, reasons, source_file, raw_record,
         ROW_NUMBER() OVER (PARTITION BY IF(reasons = '', vehicle_id, NULL)
                            ORDER BY source_file DESC, raw_record)
  FROM chk_vehicles
  UNION ALL
  SELECT 'claimants', claimant_id, reasons, source_file, raw_record,
         ROW_NUMBER() OVER (PARTITION BY IF(reasons = '', claimant_id, NULL)
                            ORDER BY source_file DESC, raw_record)
  FROM chk_claimants
  UNION ALL
  SELECT 'policies', policy_id, reasons, source_file, raw_record,
         ROW_NUMBER() OVER (PARTITION BY IF(reasons = '', policy_id, NULL)
                            ORDER BY source_file DESC, raw_record)
  FROM chk_policies
  UNION ALL
  SELECT 'claims', claim_id, reasons, source_file, raw_record,
         ROW_NUMBER() OVER (PARTITION BY IF(reasons = '', claim_id, NULL)
                            ORDER BY source_file DESC, raw_record)
  FROM chk_claims
  UNION ALL
  SELECT 'payments', payment_id, reasons, source_file, raw_record,
         ROW_NUMBER() OVER (PARTITION BY IF(reasons = '', payment_id, NULL)
                            ORDER BY source_file DESC, raw_record)
  FROM chk_payments
)
SELECT table_name, record_id,
       IF(reasons != '', reasons, 'duplicate primary key') AS reasons,
       source_file, ingest_day(source_file) AS ingest_date, raw_record,
       CURRENT_TIMESTAMP() AS quarantined_at
FROM q
WHERE reasons != '' OR rn > 1;
