# ClaimGuard ontology v0.1 (draft)

One shared vocabulary for the claims world. The BigQuery edge table (#23), the Neo4j
graph and the investigator agent (UC2) all use these names. Change it here first.

Style: a lightweight property-graph ontology. Node labels are nouns in PascalCase,
relationship types are verbs in UPPER_SNAKE_CASE, properties are snake_case and match
the silver columns. Source of data: `claimguard_silver` (contract claims_world v1.0.1).

## Diagram
```mermaid
graph LR
  Claimant -- HOLDS --> Policy
  Policy -- COVERS --> Vehicle
  Claimant -- FILED --> Claim
  Claim -- UNDER_POLICY --> Policy
  Claim -- INVOLVES --> Vehicle
  Claim -- TOWED_BY --> Vendor
  Claim -- REPAIRED_BY --> Vendor
  Claim -- TREATED_AT --> Vendor
  Claim -- PAID_TO --> Vendor
  Claimant -- HAS_PHONE --> Phone
  Claimant -- HAS_EMAIL --> Email
  Claimant -- LIVES_AT --> Address
```

## Node types
| Label | Key | Silver source | Main properties | Notes |
|---|---|---|---|---|
| `Claim` | `claim_id` | claims | loss_datetime, report_datetime, loss_city, claim_type, claimed_amount, police_report | `status` and `fraud_label` are outcomes, not known at scoring time; never used to build links |
| `Claimant` | `claimant_id` | claimants | birth_year, city, postal_fsa | Name is a hash; no raw PII |
| `Policy` | `policy_id` | policies | policy_start_date, policy_end_date, coverage_type, annual_premium | |
| `Vehicle` | `vehicle_id` | vehicles | make, model, model_year | VIN is a hash |
| `Vendor` | `vendor_id` | vendors | vendor_type (tow, repair_shop, clinic), vendor_name, city | Business, not personal data |
| `Phone` | phone hash | claimants.phone | none | Shared-identity link |
| `Email` | email hash | claimants.email | none | Shared-identity link |
| `Address` | `address_key` | claimants.address_key | none | Hash of street + city + postal code |

## Relationship types
| Type | From → To | Rule | Properties |
|---|---|---|---|
| `HOLDS` | Claimant → Policy | each Policy has exactly 1 holder | |
| `COVERS` | Policy → Vehicle | each Policy covers exactly 1 Vehicle | |
| `FILED` | Claimant → Claim | each Claim has exactly 1 filer | |
| `UNDER_POLICY` | Claim → Policy | each Claim has exactly 1 Policy | |
| `INVOLVES` | Claim → Vehicle | each Claim has exactly 1 Vehicle | |
| `TOWED_BY` | Claim → Vendor | Vendor.vendor_type = tow; 0 or 1 per Claim | |
| `REPAIRED_BY` | Claim → Vendor | Vendor.vendor_type = repair_shop; 0 or 1 per Claim | |
| `TREATED_AT` | Claim → Vendor | Vendor.vendor_type = clinic; 0 or 1 per Claim | |
| `PAID_TO` | Claim → Vendor | one per payment with a payee vendor | payment_id, paid_amount, paid_date |
| `HAS_PHONE` | Claimant → Phone | 0 or 1 per Claimant | |
| `HAS_EMAIL` | Claimant → Email | 0 or 1 per Claimant | |
| `LIVES_AT` | Claimant → Address | exactly 1 per Claimant | |

## Ring links (used by #23 and #24)
A ring link is an entity that two or more claims share. The edge table holds one row
per claim and linking entity.

| link_type | Path from a Claim | entity_id | Planted-truth name |
|---|---|---|---|
| `tow` | Claim -TOWED_BY-> Vendor | vendor_id | tow_vendor |
| `repair_shop` | Claim -REPAIRED_BY-> Vendor | vendor_id | repair_vendor |
| `clinic` | Claim -TREATED_AT-> Vendor | vendor_id | clinic_vendor |
| `phone` | Claim <-FILED- Claimant -HAS_PHONE-> Phone | phone hash | phone |
| `address` | Claim <-FILED- Claimant -LIVES_AT-> Address | address_key | address |

Not ring links in v1: `Email` (no planted ring uses it; kept for UC2), `PAID_TO` (repeats
the vendor links), `Policy` and `Vehicle` (one claimant each, so no sharing across claimants).

## Rules
1. Keys are unique per label.
2. No raw PII in the graph: person-level values are the keyed hashes from silver.
3. Time: a link counts for scoring at time T only if its claim was reported before T
   (`report_datetime < T`). No outcome fields (`status`, `fraud_label`) create links.
4. Planted truth is evaluation data. It is never loaded into the data graph.
5. A Vendor relationship must match the vendor's type (a TOWED_BY link to a clinic is invalid).

## Open questions
- Should `Email` become a ring link once the generator plants email sharing?
- Do we add a `Ring` label in Neo4j for detected clusters (outputs), kept apart from the data?
