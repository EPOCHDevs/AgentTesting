# DEV API campaign, December 7–8, 2026

The notebooks in [API Playground](../../notebooks/api-playground/README.md) retain each request, the observed result, and the checks that ran. Backend RC141, the paired Platform and Agent, and Portal build 215 were live for this campaign.

## AP07 · Continue from a fresh kernel

The first retained-key operation published version 1. A new notebook kernel sent the follow-up with the same key and the API accepted it. Reading that exact operation showed `queued` with no result. The original answer and the retained thread both remained readable.

The live checkpoint stored `acquisition_provenance`, `ai_text`, and `reuse_limitation` as null on the published answer reference. The SDK rejects explicit nulls on those optional fields. Validating the saved value reproduced the failure. Omitting those absent fields restored the exact answer ID and version in the local check. Correct the checkpoint encoding and have the internal reader accept the affected retained checkpoints. Keep the public answer contract strict. Verify the existing follow-up can resume with the same key and the same retained dataset, with one new operation and no duplicate work.

## AP08 · Run a saved study for a different period

The AAPL report correctly refused a period change because its saved input was fixed. AP05 provided the positive control. Its CPI calendar, prices, and observation windows read the execution period.

The exact AP05 definition completed once for January through June 2024. Native recorded output revision 1. The API returned `completed` with an empty answer reference. An owner-scoped read of the publication service returned `404 Execution answer not found` for the new run and `200` for the original run on the same route. The original 12-release answer still reopened. Reversed dates were rejected before execution.

The coordinator recorded that it could not confirm the publication notification. At 12:04:09 a.m. Pacific the DEV firewall recorded `NoUserAgent_HEADER` for the coordinator’s publication POST. The Native client does not attach a User-Agent. Have that client identify itself, then verify that the exact existing output revision is published and the execution exposes its answer reference. A saved execution that requires an answer should reach public completion only once that reference exists. Rereading status must remain read-only.

## Remaining coverage

- AP03 output delivery and cleanup passed. Its authored closed-trade count needs correction against the Native ledger.
- AP04 ranked pagination and counts reconciled. AP05 event dates and coverage counts reconciled across both sides of daylight saving time. Independent checks of the retained market observations are pending. Intraday 10-year Treasury yield coverage in AP05 was unavailable.
- AP06 proved that a saved, reviewed CSV can be discovered and used without embedding a source ID in the question. The same CSV saved as knowledge returned an explicit data requirement and created no answer.
- AP10 has actual data, credential-scope, and missing-answer evidence. The retryable-service and source-entitlement cases still need controlled fixtures.
- AP11 resumed a disconnected progress stream and observed the same operation. AP12 verified the direct API one-shot contract. AP13 verified owned pinned reads and missing and invalid credential refusals. A genuinely expired credential and an explicitly authorized second account are still needed for the remaining access checks.
