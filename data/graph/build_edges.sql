-- Claim-entity edge table for ring detection (issue #23, scenario S2).
-- One row per claim and shared entity it uses, for the five ring-link types in
-- docs/design/ontology.md: tow, repair_shop, clinic, phone, address.
-- Built from silver only. Only claims reported before the scoring time are used
-- (AT-S2-7), so no edge comes from information the system would not have had yet.
-- Outcome fields (status, fraud_label) and the planted truth are never read.
-- Run:
--   bq query --use_legacy_sql=false \
--     --parameter="scoring_time:TIMESTAMP:2026-01-01 00:00:00 UTC" < data/graph/build_edges.sql
-- Limitation: claimant phone and address are the current silver values; silver keeps
-- no history, so a phone changed after the scoring time would not be seen as it was.

DECLARE scoring_time TIMESTAMP DEFAULT @scoring_time;
ASSERT scoring_time IS NOT NULL AS 'scoring_time parameter is required';

CREATE OR REPLACE TABLE claimguard_gold.claim_entity_edges
CLUSTER BY link_type, entity_id
OPTIONS (
  description = 'Claim to shared-entity links for ring detection (#23); see ontology.md',
  labels = [('environment', 'dev'), ('cost_center', 'platform'),
            ('team', 'engineering'), ('application', 'claimguard')]) AS
WITH known_claims AS (
  -- Claims the system would know about at scoring time.
  SELECT claim_id, claimant_id, report_datetime,
         tow_vendor_id, repair_vendor_id, clinic_vendor_id
  FROM claimguard_silver.claims
  WHERE report_datetime < scoring_time
),
edges AS (
  -- Claim -TOWED_BY-> Vendor (tow)
  SELECT claim_id, 'tow' AS link_type, tow_vendor_id AS entity_id, claimant_id, report_datetime
  FROM known_claims
  WHERE tow_vendor_id IS NOT NULL
  UNION ALL
  -- Claim -REPAIRED_BY-> Vendor (repair_shop)
  SELECT claim_id, 'repair_shop' AS link_type, repair_vendor_id, claimant_id, report_datetime
  FROM known_claims
  WHERE repair_vendor_id IS NOT NULL
  UNION ALL
  -- Claim -TREATED_AT-> Vendor (clinic)
  SELECT claim_id, 'clinic' AS link_type, clinic_vendor_id, claimant_id, report_datetime
  FROM known_claims
  WHERE clinic_vendor_id IS NOT NULL
  UNION ALL
  -- Claim <-FILED- Claimant -HAS_PHONE-> Phone (keyed hash)
  SELECT k.claim_id, 'phone' AS link_type, c.phone, k.claimant_id, k.report_datetime
  FROM known_claims AS k
  JOIN claimguard_silver.claimants AS c USING (claimant_id)
  WHERE c.phone IS NOT NULL
  UNION ALL
  -- Claim <-FILED- Claimant -LIVES_AT-> Address (keyed hash of street, city, postal code)
  SELECT k.claim_id, 'address' AS link_type, c.address_key, k.claimant_id, k.report_datetime
  FROM known_claims AS k
  JOIN claimguard_silver.claimants AS c USING (claimant_id)
  WHERE c.address_key IS NOT NULL
)
SELECT
  claim_id, link_type, entity_id, claimant_id, report_datetime,
  scoring_time AS scored_as_of
FROM edges;
