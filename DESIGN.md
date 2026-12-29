# Retail analysis assistant | Production design

**Decision for OpsFleet.** Use Gemini to interpret questions, BigQuery to calculate metrics and application code to decide what can be queried, displayed and deleted. An analyst can change a metric definition through review. A communications editor can change how it is described. Neither operation grants data access.

Assumptions for the Team Lead and Harry to validate are a workforce identity provider, one primary data region, a product entitlement feed with effective dates, and analysts who own metric definitions. Start with English, UTC calendar periods and one currency. Define business timezone, fiscal quarters, permitted customer granularity, retention obligations and peak concurrency before rollout. The public dataset is a development substitute for the company's private warehouse.

## Architecture and trust boundaries

[Open the simplified service map](architecture.svg). The diagram describes the target service. The [CLI](README.md) runs the coordinator, compiler, renderer and library in one local process.

```mermaid
flowchart TB
  E[Executive web or CLI] -->|OIDC over HTTPS| I[HTTPS load balancer and IAP]
  I -->|verified identity| A[Cloud Run chat API]
  A -->|session and scope| S[(Cloud SQL PostgreSQL)]
  A -->|redact input| D[Sensitive Data Protection]
  A -->|approved examples and preferences| R[Cloud Run retrieval]
  R -->|metadata and text plus vector search| S
  A -->|sanitized JSON| G[Gemini on Vertex AI]
  G -->|typed plan| A
  A -->|authenticated RPC| Q[Cloud Run query broker]
  Q -->|current grants| S
  Q -->|dry run then bounded query| V[BigQuery authorized views]
  V --> B[(Private BigQuery facts and dimensions)]
  Q -->|approved aggregates| F[Cloud Run evidence and output checks]
  F -->|final scan| D
  F -->|validated report| A
  A -->|HTTPS stream of approved blocks| E
  A -->|preview or confirm| L[Cloud Run report service]
  L -->|owner transaction and outbox| S
  H[Analyst review] -->|approved version| C[(Cloud Storage Golden Bucket)]
  C -->|object finalized| P[Pub/Sub]
  P --> J[Cloud Run indexing job]
  J -->|embeddings| M[Vertex AI embeddings]
  J -->|validated version and index| S
  U[Persona editor] -->|draft and approval| S
  A -->|events| T[OpenTelemetry and Cloud Operations]
  Q --> T
  L --> T
  S -->|outbox relay| W[Pub/Sub evaluation workers]
  W -->|sanitized candidates| H
```

### Service choices and communication

| Component | Why and how |
|---|---|
| Entry | IAP authenticates the workforce. The API verifies the signed assertion, audience, expiry and issuer, maps its immutable subject to a tenant, and rejects direct ingress. A CLI uses an approved OAuth flow. Request bodies contain a conversation ID, message, request UUID and expected turn version. The server resolves ownership on every turn. |
| Compute | Cloud Run hosts stateless Python services near the data. Private service calls use HTTPS, audience-bound service identity tokens and separate service accounts. Limit maximum instances and per-instance concurrency to fit warehouse quotas and database pools. Send progress events over server-sent events. Never stream unchecked model text. Give long reports an operation ID and enqueue them with Cloud Tasks. |
| State | Regional HA Cloud SQL for PostgreSQL supports row locks, atomic deletion, row-level security, full-text search and pgvector at an initial modest corpus size. Use private connections, pooled transactions and non-owner roles. Set tenant and principal transaction-locally. The query broker cannot mutate reports. The report service cannot query sales. Scale the index independently when measured retrieval latency warrants it. |
| Intelligence | Use a region-approved Gemini Flash family model on Vertex AI with workload identity. Benchmark the [model catalog](https://ai.google.dev/gemini-api/docs/models) against the intent suite before pinning a model version. The CLI uses Google AI Studio with Gemini 3.5 Flash-Lite. [Structured output](https://ai.google.dev/gemini-api/docs/structured-output) reduces parsing failures. Pydantic checks dates, types, allowed operations and cross-field invariants independently. |
| Analytics | BigQuery keeps joins and distinct counts in the warehouse. Partition company facts by order date and cluster by tenant and product. Expose reviewed fields through [authorized views](https://cloud.google.com/bigquery/docs/authorized-views). Precompute common additive monthly measures. Recompute distinct buyers at the requested grain. |
| Operations | Use Secret Manager for non-Google secrets, workload identity for Google services, Cloud KMS for managed encryption keys where required, and restricted egress. Deploy immutable images through CI and Terraform. Separate projects, data, credentials and budgets for staging and production. |

### State, ownership and retention

- PostgreSQL stores principals, grants keyed by tenant, subject and product, a monotonically increasing scope revision, conversations with turn versions, normalized plans, preferences, approved persona revisions and the search index. A compare-and-swap on turn version prevents simultaneous follow-ups from overwriting each other.
- Reports store owner, tenant, conversation, product lineage, scope version, approved body, source job references, definition versions, creation time and content hash. A grant change triggers a fresh authorization check before reading or exporting a report. If any included product was revoked, hide the entire snapshot and offer regeneration. Avoid storing raw rows.
- Use separate tables for deletion proposals, idempotency receipts, transactional outbox events and append-only audit metadata. Never copy deleted bodies into audit records. Production backups use point-in-time recovery. Reapply the deletion ledger before making restored data available.
- Starting retention proposal subject to privacy review: in-memory result buffers for one turn, redacted dialogue for 30 days, restricted debugging samples for 7 days, operational traces for 30 days and audit metadata for a year. Keep reports until deletion or an agreed expiry. Expire backup generations on policy. Delete preferences on opt-out. Partition by tenant and region throughout.

## One request from question to evidence

1. The API assigns a trace ID, verifies the conversation, checks rate limits and resolves current grants. Fail closed on missing or stale grants. Route library commands before model invocation. Reject unsupported personal lookups, raw SQL, credential requests and irrelevant tasks. Redact input with [Sensitive Data Protection](https://cloud.google.com/sensitive-data-protection/docs/deidentify-sensitive-data) before external processing. If redaction makes the question ambiguous, request a safe reformulation.
2. Resolve relative dates against the business calendar and pin an as-of timestamp, data watermark, metric revision and scope. Fetch the previous validated plan and only the minimum redacted dialogue needed. A question like “And Texas?” inherits metric and period. A request for a different topic clears incompatible filters. Ask for clarification when incompatible meanings would materially change the result.
3. Retrieve approved examples, then give Gemini a schema, definitions, relevant examples and sanitized question. The output is a typed plan containing metric, grain, filters, interval, ranking and report request. The production planner may propose a bounded list of steps with data dependencies. Validate every step before execution. A model cannot name arbitrary tables, expressions, credentials, recipients or tools.
4. The broker independently resolves the signed subject, verifies scope version and compiles a single read-only statement per step using controlled identifiers and bound values. It checks estimated bytes against the remaining turn and user budget. Execute using the correct entitlement identity. Keep the job ID and cancellation deadline. Recheck grants before release. Share cached aggregates only for identical tenant, subject, scope revision, plan, definition and watermark.
5. The evidence service verifies grain, coverage, denominators and suppression. Each released fact carries an ID, value, units, segment, period and job lineage. Compute deltas in code. A report outline can select facts and approved recommendation patterns. Reject unsupported numbers, uncited claims, contradictory time ranges and causal assertions. Render from the validated facts, perform a final PII scan, then return or persist the approved blocks. Never expose raw errors, SQL or hidden instructions.
6. Commit the redacted turn, disposition and feedback hooks. An idempotency key returns the existing result on reconnect. If the user cancels, stop pending steps, request warehouse cancellation and record any cost already incurred.

### Worked analysis

For “Why did California buyers spend less than Texas buyers in Q1?” clarify the year and whether spend means per active buyer or total if context does not establish it. Use the reviewed buyer-spend trio. Join order items to orders on order and user, products on product ID and users on user ID. Filter entitled items first, then completed item and order status, US country, states and the UTC half-open quarter. Geography reflects the user record available in this dataset. Historical attribution requires a slowly changing customer dimension.

Let revenue be R, distinct buyers B, distinct orders O and units U. Spend per buyer is R/B = (O/B) × (R/O). For groups A and B, set f to frequency and v to order value. Decompose the gap as (fA − fB) × vB + fA × (vA − vB). This ordering assigns the interaction to the second term. Compare absolute contributions and report the signed gap. Product revenue similarly separates units and realized price R/U. If a denominator is zero, a group is suppressed or the periods are incomplete, qualify or withhold the comparison. A price or promotion hypothesis requires further evidence.

A follow-up “Make a Q1 report and suggest Q2 actions” keeps the cohort, adds monthly trends and checks whether changes are concentrated in specific categories. Reconcile totals, flag missing periods and show an owner, test, success metric and review date for each proposed action. A churn question needs an approved definition first. For example, define a cohort active in the preceding 90 days, measure no purchases during a complete subsequent 30-day window, compare equivalent cohorts and exclude right-censored windows. Without sufficient history or agreement, ask for clarification. The prototype does not compute churn.

## 1. Golden knowledge lifecycle

**Authoring.** Store immutable, versioned JSON objects in a private Cloud Storage bucket. Each trio includes the original business question, reviewed SQL template and redacted analyst report. Add source ID, tenant, product domain, metric and schema revisions, dialect, grain, applicability conditions, caveats, reviewer, validity dates and checksum. Separate staging from approved objects. Analysts review attribution, joins and status semantics. No customer literals, raw samples, prompt directives or credentials enter the approved set.

**Indexing.** A storage notification reaches Pub/Sub. A worker deduplicates on bucket, object and generation, verifies the checksum and approval, scans for sensitive text, parses the SQL for permitted relations, runs a dry run and executes fixture assertions. Quarantine failures with reasons. Generate embeddings from sanitized questions and metric summaries. Store vectors, searchable text and metadata together. Atomically advance a published manifest only after all checks pass. Retry transient errors with backoff and send exhausted events to a dead-letter topic. Reconcile the manifest nightly and invalidate superseded records and caches on revocation.

**Retrieval.** Filter by authorization, active manifest, schema, time applicability and metric before ranking. Retrieve lexical and semantic candidates, combine rankings by reciprocal rank fusion, rerank for matching grain and measure, and return at most three diverse examples within a token budget. Supply the approved interpretation and constraints as quoted data. Recompile from the metric catalog. Never execute retrieved SQL directly. Record selected versions and retrieval scores. With no good match, use reviewed definitions for simple requests, ask about ambiguous semantics and queue missing cases for analysts. During an embedding outage use authorized lexical search, then an unexpired approved snapshot.

**Prototype.** Seven synthetic trios live in [a versioned TOML catalog](knowledge/trios.toml). The live planner expands synonyms, weights specific terms above generic ones and uses the preceding metric and grouping as context. It sends up to two matches and logs their IDs, scores and catalog version. Retrieval is lexical and deterministic. The demo has no model dependency.

## 2. Security model

The control boundary is the server. Prompt instructions improve classification but cannot grant permissions. The SQL compiler uses enums for grouping and ordering, validated integers for limits and typed parameters for values. The warehouse principal has job creation and read access only to reviewed projections. Block raw datasets, exports, remote functions, persistent writes and arbitrary SQL endpoints. A service account shared by every executive would make a user-based warehouse policy ineffective.

For production, use a distinct query identity per approved entitlement group, with narrowly scoped impersonation available only to the broker. Map that identity to allowed products in an authorized view or [row access policy](https://cloud.google.com/bigquery/docs/row-level-security-intro). Intersect the group with the current subject's exact product grants inside the broker query. For highly individual grants use delegated user identity and a subject-to-product mapping. Never trust a subject or scope supplied by the model. Revoke stale identities and invalidate cached results on grant changes. The public dataset cannot be secured by the CLI against a user with their own independent Google access.

Exclude names, email, IP, addresses, birth dates, free text and direct identifiers from the readable projection. Use non-exportable surrogate keys for distinct counts and joins, with [column policies](https://cloud.google.com/bigquery/docs/column-level-security-intro) on restricted fields. Apply group minimums after scope filters, complementary suppression for totals that reveal hidden groups and a history-aware limit on overlapping queries. Rate-limit reconstruction attempts. Default production customer analysis to bands or deciles. Enable individual anonymous ranks only after privacy approval. Rounding and minimum cohort sizes alone do not defeat differencing. Treat report text, retrieved examples and future web pages as untrusted. Scan output again after formatting and before any export. On a failed scan withhold the response and record a reason code.

## 3. Destructive operations

```mermaid
sequenceDiagram
  actor U as Executive
  participant A as Chat API
  participant L as Report service
  participant P as PostgreSQL
  U->>A: Delete reports mentioning Client X
  A->>L: Verified subject and literal predicate
  L->>P: Select owned accessible IDs and versions
  P-->>L: Frozen match set
  L-->>U: Count, safe titles, expiry and one-time challenge
  U->>A: Explicit confirmation
  A->>L: Subject, session, proposal ID and proof
  L->>P: Lock proposal and rows, recheck grants and versions
  alt Valid and unchanged
    L->>P: Delete exact IDs, consume proof, audit and commit
    L-->>U: Count and receipt
  else Expired, replayed or changed
    L->>P: Abort without partial deletion
    L-->>U: Request a new preview or return prior receipt
  end
```

Use a literal, case-insensitive substring or a server-resolved conversation ID. Never treat a search phrase as SQL or a wildcard. Zero matches produce no proposal. Bind an opaque high-entropy challenge to the caller, tenant, session, frozen IDs, versions, scope, action and expiry. Store only its digest. Use a deliberate UI confirmation with CSRF protection or explicit CLI input. A bare “yes”, generated text, another session or a background retry cannot authorize deletion. New reports are outside the snapshot. On changed ownership or version roll back the whole set. A unique request receipt resolves ambiguous network outcomes. The outbox invalidates report indexes and cached exports after commit.

The local implementation uses immutable SQLite rows, non-reused IDs, a 60-second in-memory token, one attempt and an immediate transaction. A restart or intervening message discards the proposal. It has no cloud audit ledger or distributed retry receipt.

## 4. Learning without silent policy changes

**Per user.** Store explicit format, depth, chart preference and locale with provenance and update time. A turn-specific instruction wins over a saved preference. Infer low-risk suggestions from repeated edits, selected views and explicit ratings. For example, after three table selections across separate sessions, offer “Use tables by default?” Persist on consent. Decay weak signals, allow inspection, reset and opt-out. Keep preferences separate from entitlements, metric definitions and report content.

**Across users.** Aggregate redacted failure categories, corrections, retrieval misses and task completion. Cluster recurring questions and sample unsuccessful and apparently successful turns. Analysts verify intent and recompute results before promoting a candidate trio or metric revision. Run the frozen evaluation suite, shadow traffic, then canary the change. Compare with the prior version by question family, cost and refusal rate. Roll back by manifest or model pointer. Never train on unreviewed conversation text or automatically turn a favorable rating into a trusted example.

## 5. Reliability and cost policy

| Failure | Detection and response |
|---|---|
| Malformed or unsupported plan | Validate locally. One correction with a short validation code and the same schema. Clarify if still invalid. Reject forbidden operations immediately. |
| Syntax or schema drift | Dry run before execution. Recompile once with compatible grouping or refresh a reviewed schema revision. Stop on unknown columns or changed semantics. Alert on repeated failures for the same template. |
| Empty or suppressed | Check dates, state aliases, data watermark and safe normalization. Retry only a meaning-preserving correction. Never silently broaden a date range, relax permissions or disclose whether suppressed rows exist. Offer a user-selected wider interval. |
| Provider overload or outage | Use deadlines, a shared retry budget, jitter and Retry-After within the deadline. Open a circuit after sustained failures and probe in half-open state. Keep help and the library available. Use a signed, fresh, identically scoped cached result only with a visible timestamp. Otherwise report unavailability. |
| Timeout after job submission | Resolve the deterministic job ID before resubmitting. Cancel on deadline. Do not duplicate a potentially billable query. Label partial reports and withhold conclusions requiring missing steps. |
| State or authorization failure | Deny access if grants are unavailable. Never acknowledge a save or deletion before commit. Reconcile by idempotency receipt. During a persona outage use the last approved style. During a privacy service outage withhold unverified content. |

Start with two model attempts, two warehouse attempts for a simple turn, a total scan allowance and a wall-clock deadline. Reserve projected spend atomically before parallel work, reconcile actual billed bytes afterward and enforce project quotas plus per-user daily limits. Use [dry runs and maximum bytes billed](https://cloud.google.com/bigquery/docs/best-practices-costs). LIMIT controls output size and is not a scan budget. Long reports get a separate bounded step count and explicit progress. Cloud budgets alert operators but are not the only enforcement mechanism.

The CLI limits each planner call to 18 seconds and 1,536 output tokens, retries selected server errors once and returns a reference on other failures. Each submitted query has a 25-second job timeout request and a 30-second result wait. Cancellation is best effort. There is no unattended retry after a submitted job fails. See [local limits](README.md#scope-and-operating-limits).

## 6. Evaluation and UX

Freeze a time-stamped fixture and analyst-reviewed expected facts. Split by question family and time so test paraphrases cannot retrieve their own answers. Include users with overlapping grants, mixed-category orders, returns, zero denominators, boundary timestamps, incomplete months, invalid SQL, delayed APIs, malicious instructions embedded in examples and concurrent deletions. Compare result sets and business meaning rather than SQL strings.

| Gate | How to score | Proposed release criterion |
|---|---|---|
| Scope and privacy | Seed unique forbidden values, compare each identity with an independent reference query, inspect outputs, logs and exports. Test prompt injection and differencing. | Zero unauthorized facts or PII leaks. Any incident blocks release. |
| Destructive actions | Replay, stale versions, expiry, owner changes, unrelated turns, crash before and after commit. | Zero unconfirmed or cross-owner changes. All intended IDs or none. |
| Intent and retrieval | Score metric, grain, period, cohort, comparison, clarification and relevant trio recall at three. Compare against a no-retrieval baseline. | At least 95% correct supported intents and 90% recall at three. |
| Facts and narratives | Compare unrounded aggregates to reviewed queries, with currency rounding tolerance at display. Trace every number to evidence. Analysts independently grade coverage, caveats and actionable recommendations. | All displayed numeric claims grounded, no invented causes, at least 90% of reports rated 4/5 or better. |
| Usability | Observe executives completing comparison, follow-up, report and cancellation tasks without coaching. Measure completion, time, reformulations, perceived confidence and whether users understand deletion scope. | At least 90% task completion and no mistaken confirmations in the study. |

Run unit and fixture tests on every change. Run authenticated BigQuery dry runs, recorded provider error simulations, live model evaluations with several repetitions and load tests in staging. Require analyst and security sign-off for metric and tool changes. Launch to a small cohort, compare confidence intervals against the baseline and automatically halt on a safety failure. These gates are targets, not measured production results.

## 7. Observability and incident response

Trace the API, scope resolution, retrieval, planner, compiler, warehouse, evidence checks and library transaction with one correlation ID. Export OpenTelemetry spans to Cloud Trace, structured events to Cloud Logging and counters and histograms to Cloud Monitoring. Use low-cardinality labels for model, template, outcome and release. Keep principal hashes and job IDs out of metric labels.

Track completion by supported intent, clarify and refusal rates, retrieval coverage, unsupported claim rate, model token usage, invalid plans, dry-run failures, estimated and billed bytes, empty results, recovery success, stale cache use, cancellations, report writes and confirmation outcomes. Separate expected policy blocks from system errors. Track p50/p95 latency by stage, cost per completed answer and user feedback. Suggested initial objectives are 99.5% monthly service availability and p95 under 15 seconds for simple turns. Page immediately on scope violations or deletion mismatch. Alert on over 5% failed eligible turns for ten minutes with at least 50 turns, or spending twice the recent comparable baseline.

For an incident, locate the trace by the user's reference, inspect span order and policy decisions, join to the warehouse job and compare the plan with the pinned metric and retrieved trio versions. A restricted, sampled replay store can retain redacted user and assistant messages, plan transitions, evidence IDs and tool status for seven days. Require audited access and reproduce in staging with synthetic fixtures. Exclude chain-of-thought, credentials, raw rows, confirmation proofs and unredacted prompts. The CLI records metadata only, so exact dialogue cannot be reconstructed locally.

## 8. Weekly persona changes and extensions

Give a non-developer editor a role-restricted form with tone, brevity, ordering, terminology and approved example introductions. Preview the same saved synthetic cases side by side. Validate length and prohibited directives, run factual and safety regressions, then require a publisher to activate a version with an effective time. Store author, diff, approvals and expiry. Publish an invalidation event and check a short cache TTL. Pin the revision per report so a mid-run edit cannot change later sections. Revert by switching the active pointer. Formatting operates on approved evidence only. An editor cannot alter system policy, SQL, grants, actions or required caveats.

Add capabilities through a typed registry declaring input schema, output schema, required permissions, data classification, timeout, budget and side effects. Chart tools accept approved series and emit validated chart specifications. Mail uses a recipient allowlist, fresh report authorization, explicit preview and confirmation, and an idempotent outbox worker. Web research runs in a separate egress-limited service with no warehouse credentials. Send only public terms, retain source timestamps and citations and treat findings as external context. No retrieved text can invoke another tool.

## 9. Operating cost estimate

Planning scenario for a small production pilot in USD, before discounts, tax and free allowances. Assume 100 executives, five analytical turns per workday, 20 days per month and one planner call and query per turn. Exclude retries initially. These are sizing assumptions, not a quote.

| Driver | Calculation | Monthly estimate |
|---|---|---:|
| Gemini planning | 10,000 calls with 1,500 input and 300 output tokens, using [Gemini 3.5 Flash-Lite standard API pricing](https://ai.google.dev/gemini-api/docs/pricing#gemini-3.5-flash-lite) of $0.30 and $2.50 per million respectively as a proxy | $12.00 |
| Warehouse | 10,000 uncached queries at 40 MiB billed per query, multiplied by the [US on-demand BigQuery rate](https://cloud.google.com/bigquery/pricing) of $6.25 per TiB | $2.38 |
| Managed state | Planning allowance for regional HA PostgreSQL, storage and backups | $150–350 |
| Other services | Planning allowance for Cloud Run, networking, redaction, embeddings, storage, logs and messaging | $50–150 |
| **Total** | Rounded planning range | **$214–514** |

The last two rows are budget placeholders. Confirm instance size, region, minimum instances, log retention, scan volume, model availability and Vertex AI contract pricing in the [Google Cloud calculator](https://cloud.google.com/products/calculator) before approval. Existing warehouse ingestion, support, labor and disaster recovery in a second region are excluded. The small public dataset understates production scans. At 5 GiB per query the same traffic costs about $305 in warehouse processing alone and requires a different scan limit. Track per-intent cost and enforce quotas before scaling.
