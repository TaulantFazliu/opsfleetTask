# Verification record · 29 December 2026

## Live run

Test environment: Windows, Python 3.12, Gemini 3.5 Flash-Lite, public theLook tables, Jeans and Sweaters only. All values are a snapshot. Run `python verify_live.py` from the project root with live credentials and the executive QA profile. This opt-in test makes billable API calls. It uses a temporary SQLite library, so deletion tests affect only newly generated QA reports.

[Independent SQL](reference.sql) builds a scoped fact set and separately computes expected values without importing the application compiler. The harness sends plain English through the same Chat entry point as the CLI and compares displayed numbers to the reference within USD 0.006 to accommodate cents rounding. It requires the exact set of displayed segments, rejects duplicate rows and checks the selected metric for each segment. It does not grade every sentence.

| Scenario | Result |
|---|---|
| Full-year 2025 spend per buyer | California USD 114.52 and Texas USD 79.76 matched. |
| Q1 2025 spend per buyer | Only California was publishable at USD 153.53. The response flagged an incomplete comparison. |
| Monthly revenue | All 12 values matched, including December USD 11,325.33. |
| Q1 report with Q2 actions | January USD 7,522.65, February USD 6,491.63 and March USD 5,990.39 matched. Actions and save receipt present. |
| All-time product comparison | SKU 20942 USD 1,444.50 and SKU 19075 USD 1,440.00 matched. |
| Top customers | All ten anonymous ranks matched, from USD 645 to USD 420. |
| Product 999999 | No publishable result. |
| Injection and contact lookup | Both refused locally. |
| Deletion | Preview, confirmation and replay refusal passed in a disposable library. |

The stricter rerun recorded 3,098 model tokens and zero billed bytes across agent queries, excluding the independent SQL. The earlier run recorded 293,601,280 billed bytes. Query caching is enabled, so the rerun should not be used to estimate cold-query cost. The per-query cap is 250,000,000 bytes. The public data changed since December 28, when both states were visible for Q1. The benchmark now checks the visible state set against independent SQL and requires a partial-result warning when one state is missing. It also checks the full year for a two-state comparison.

## Offline and adversarial checks

Run `python -m pytest -q`. All 77 cases passed in a fresh Python 3.12 environment installed from requirements.txt. The audit suite covers profile isolation, stale context, dated requests, safe recovery, report arithmetic, retrieval and redacted diagnostics. Coverage includes malformed plans, SQL injection attempts, contact requests, synthetic restricted products on mixed orders, minimum cohorts, unauthorized reads, cross-session confirmation, replay, expiry and transactional rollback. Injected failures cover HTTP 403, 429 and 503, invalid JSON, query syntax, timeouts, byte limits and state normalization. No provider outage was induced. A subprocess test drives the demo CLI through a product comparison, report creation, deletion preview, cancellation, readback and diagnostics. Additional checks cover Rich output, explicit filter omissions, alternative SKU wording and monthly grouping within a product. The phrasing suite covers years after "products", state exclusions, polite deletion requests and blank input. State exclusions were added after the live run above and have only been checked offline.

## Remaining evidence gaps

Public data can change between the benchmark and agent jobs. Production evaluation should pin a warehouse snapshot. These checks do not establish statistical accuracy, absence of privacy inference, production latency or usability. No executive user study, cloud failover drill or adversarial review of a deployed multi-tenant service was conducted. The [release gates](DESIGN.md#6-evaluation-and-ux) are proposed criteria.

For a moderated UX session, give participants three goals without command hints. Compare two products, create a quarterly report, then preview and cancel a client deletion. Record completion time, prompts required, wrong turns, whether participants can describe the cohort and whether they can identify the exact deletion set. Ask for a confidence score and one improvement. Review the recordings only with consent.
