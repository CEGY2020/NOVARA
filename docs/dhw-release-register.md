# DHW customer release — development register v1
Status: development only; no production deployment authorized by this register.

| Phase | Status / acceptance gate |
|---|---|
| 1 Audit | Initial source review complete; full authorization and deployment review pending. |
| 2 Data | Monitoring policy module and tests added; ingestion contract, scheduler and device commands pending. |
| 3 Customer setup | Use private database records only; verify mapping and permissions before enrollment. |
| 4 Core | Reuse system charts; replace hard-coded labels/status with authorized data and freshness. |
| 5 Alert | Validation foundation added; persistence, bilingual delivery, acknowledgment and escalation pending. |
| 6 Languages | Per-user English/Spanish UI and message catalog pending. |
| 7 Assist | Scoped read access, guided setup, verified troubleshooting, confirmation and audit pending. |
| 8 QA | Unit tests supplied; execution and integration tests pending. |
| 9 Release | Secure read-only pilot first, advanced functionality after acceptance. |

## Data contract proposal
Private S3 transfer, least-privilege access, UTC timestamps, trusted device-to-system mapping, idempotent ingestion and duplicate/out-of-order handling. Preserve original readings. Provider must confirm whether one-minute data is sampled, transmitted and exported at one-minute cadence, and how command acknowledgments and device-side timeout work. Store desired and confirmed cadence separately. Use per-system persisted leases, scheduled expiry and warning delivery with deduplication. Expiry must not clear unresolved alarms. No customer identifiers, credentials, readings or contact details in this public repository.

## Release gates
Require server-side authorization on all customer routes and direct object access, including photos and exports; deny missing/invalid sessions. Verify deployed API and alternate routes. Test cross-customer denial, revoked users, stale data and system/site mismatches. Existing charts and login code must be regression tested. No simulated data labeled live. No automatic equipment adjustments.

## Proposed defaults
15-minute normal cadence; one-minute enhanced cadence; 60-minute lease; warning 10 minutes before expiration. Maximum lease of 24 hours is a proposed implementation guardrail, not a customer-approved safety limit. Alarm thresholds must come from approved per-system policy; test values are synthetic. Agent cannot bypass policy.

## Dependencies
Provider bucket contract and sample export via private channel; secure AWS deployment access; verified device mappings; approved operating limits; verified email/SMS delivery configuration; private account enrollment. Support guidance must be reviewed against manufacturer documentation and user qualifications.

## Tests
Run `python -m unittest test_dhw_monitoring_policy` in a non-production environment. Tests in this branch are not evidence of deployed behavior.
