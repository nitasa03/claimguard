-- Checks on the claim-entity edge table (issue #23).
-- Sections:
--   edges / entities / busiest_entity : size of each link type; the busiest entity's
--                                       claim count shows hubs (S2 failure mode)
--   check                             : must be 0 (leakage AT-S2-7, orphans, ontology rule 5)
--   fingerprint                       : one number for the whole table; a re-run on the
--                                       same data must give the same value (AT-S2-6)
-- Run: bq query --use_legacy_sql=false --format=pretty < data/graph/graph_check.sql
WITH e AS (
  SELECT * FROM claimguard_gold.claim_entity_edges
),
per_type AS (
  SELECT link_type, COUNT(*) AS edges, COUNT(DISTINCT entity_id) AS entities,
         MAX(claims_per_entity) AS busiest_entity
  FROM (
    SELECT link_type, entity_id, COUNT(*) OVER (PARTITION BY link_type, entity_id)
             AS claims_per_entity
    FROM e
  )
  GROUP BY link_type
)
SELECT 'edges' AS section, link_type AS name, edges AS value FROM per_type
UNION ALL
SELECT 'entities', link_type, entities FROM per_type
UNION ALL
SELECT 'busiest_entity', link_type, busiest_entity FROM per_type
UNION ALL
-- AT-S2-7: no edge from a claim reported at or after the scoring time.
SELECT 'check', 'leaking_rows', COUNTIF(report_datetime >= scored_as_of) FROM e
UNION ALL
-- Every edge points to a claim that exists in silver.
SELECT 'check', 'orphan_claims', COUNT(*)
FROM e LEFT JOIN claimguard_silver.claims AS c USING (claim_id)
WHERE c.claim_id IS NULL
UNION ALL
-- Ontology rule 5: a vendor link must match the vendor's type.
SELECT 'check', 'vendor_type_mismatch', COUNT(*)
FROM e LEFT JOIN claimguard_silver.vendors AS v ON v.vendor_id = e.entity_id
WHERE e.link_type IN ('tow', 'repair_shop', 'clinic')
  AND (v.vendor_id IS NULL OR v.vendor_type != e.link_type)
UNION ALL
-- Exactly one scoring time per build.
SELECT 'check', 'extra_scoring_times', COUNT(DISTINCT scored_as_of) - 1 FROM e
UNION ALL
-- No edge twice (a duplicate would also cancel itself out of the XOR fingerprint).
SELECT 'check', 'duplicate_edges',
       COUNT(*) - COUNT(DISTINCT CONCAT(claim_id, '|', link_type, '|', entity_id))
FROM e
UNION ALL
-- AT-S2-6: order-independent fingerprint of every edge.
SELECT 'fingerprint', 'all_edges',
       BIT_XOR(FARM_FINGERPRINT(CONCAT(claim_id, '|', link_type, '|', entity_id)))
FROM e
ORDER BY section, name;
