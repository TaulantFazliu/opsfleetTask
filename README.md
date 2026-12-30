# OpsFleet | Retail analysis assistant

A Python CLI for executive questions about theLook eCommerce. Gemini maps a question and its follow-up context to a typed analysis plan. Python builds parameterized GoogleSQL, BigQuery computes the facts, and a deterministic renderer explains them. The model never sees transaction rows, executes SQL, or controls deletion.

**Start with the [production architecture and technical design](DESIGN.md)** for the Mermaid diagram, security boundaries, analyst knowledge pipeline, failure handling, evaluation and rollout. The runnable prototype implements a narrower set of capabilities, described below.

![Production service map](architecture.svg)

[Verification and live examples](EVALUATION.md) | [Operating cost assumptions](DESIGN.md#9-operating-cost-estimate)
## Run locally

Use Python 3.12 with an isolated environment. From the project directory in PowerShell run

~~~powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m pytest -q
python chat.py --demo
~~~

On macOS or Linux replace the first two commands with `python3.12 -m venv .venv` and `source .venv/bin/activate`. If activation is disabled in PowerShell, use `.\.venv\Scripts\python.exe` in place of `python` for each command. No Docker or credentials are needed for tests or demo.

### Five-minute walkthrough

The demo uses a small phrase matcher and an in-memory SQLite fixture. It contains 24 buyers, two Jeans products, one Sweaters product and a restricted product worth USD 9,000 per order. Dates run from January through June 2025. Type these lines one at a time.

~~~text
what data is available?
total revenue
compare California and Texas
why?
reset
compare products 101 and 102
reset
create a Q1 2025 report for Client X
what about Q2?
reports
show report 1
delete all reports mentioning Client X
cancel
delete all the reports we made in this conversation
~~~

On a fresh library the Q1 report is #1. Use the actual ID from `reports` on subsequent runs. The final command previews the matching IDs. Type `confirm` followed by a space and the displayed token within 60 seconds to delete them. Any other input cancels. Type `exit` to leave. Try `top customers`, `show customer emails` and `product 999` after separate resets.

Expected demo results include USD 6,408 across six months. The Q1 monthly rows are March 1,044, February 996 and January 948, totaling USD 2,988. March is 4.8% above February. Both had 24 buyers and one order per buyer, so the observed difference comes from order value. The report recommends checking period completeness and running a controlled pilot. No cause is inferred from transaction data.

Try `revenue by product` followed by `compare the top two`. After a reset, try `monthly revenue for product 101` or `top 2 customers by total spend`. After a quarterly answer, `previous quarter` preserves filters and moves the date window back one full quarter.

### Check access and diagnostics

Run `python chat.py --demo --profile knitwear` in a second session. Ask for `revenue by product`. The default denim profile sees only 101 and 102 (USD 6,408 combined). Knitwear sees only 201 (USD 7,200). Neither sees 999 or the other profile's saved reports. Demo profiles are selectable simulations.

The synthetic clock is July 1, 2025. Ask `How did sales drop last month?` to compare June with May. Revenue actually rose 4.2%. `Monthly revenue for 2024` should prompt for a different period. Empty, rejected or failed analysis clears follow-up context. After `product 999`, a bare `create a report` asks for a fresh scope. For empty grouped results, `total with same filters` explicitly requests a new aggregate with the same dates and filters. Automatic retries can change grouping syntax or normalize a known state spelling.

Use `diagnostics` for up to 100 recent session turns and the last five event sequences. Failures count provider/application errors and budget denials. Recovery counts turns with retries or requested recovery that returned an analysis. `trace` inspects the last turn and `trace ID` looks up a session reference. `--debug` mirrors redacted events to stderr. Diagnostics cancel any pending deletion.

### Live Gemini and BigQuery

1. Use a Google Cloud project with the BigQuery API enabled, query billing or sandbox capacity, permission to create query jobs (BigQuery Job User) and access to the public dataset. Follow [client setup](https://cloud.google.com/bigquery/docs/reference/libraries) and [Application Default Credentials](https://cloud.google.com/docs/authentication/provide-credentials-adc). For local development install the Google Cloud CLI and run `gcloud auth application-default login`. The billing project differs from the public data project.
2. Create a [Gemini API key](https://aistudio.google.com/apikey) with model access. Check [project rate limits](https://aistudio.google.com/rate-limit). The default is `gemini-3.5-flash-lite`. Set `GEMINI_MODEL` to another available [structured-output model](https://ai.google.dev/gemini-api/docs/structured-output) if needed.
3. Run `python access.py` to print the current Windows SID or POSIX UID. The operator creates a UTF-8 `grants.json` beside the code mapping that exact identifier to `denim` (Jeans), `knitwear` (Sweaters) or `executive` (both). An example for a POSIX account with UID 1000 is `{"uid:1000":"executive"}`. Use the actual identifier. Protect the policy and code from modification. Unknown accounts are denied. Restart the CLI after grant changes. Earlier reports owned by environment-based identities remain in the database but are inaccessible under new identities.
4. Copy `.env.example` to `.env` beside chat.py, fill in the key and billing project, and run `python chat.py`. Use a private machine. The local file stores the key in plain text and must stay out of shared files. In interactive terminals Rich formats tables and shows progress. Redirected sessions produce plain text.

Alternatively, set process variables in PowerShell and start the CLI.

~~~powershell
$env:GOOGLE_CLOUD_PROJECT = "your-query-project"
$env:GEMINI_API_KEY = [System.Net.NetworkCredential]::new("", (Read-Host "Gemini API key" -AsSecureString)).Password
python chat.py
~~~

On POSIX systems export the same two variables from your shell or secret manager. Existing environment variables take precedence over .env. Keep the key outside source control. Enter only non-sensitive questions. The live API receives the question after basic screening, up to two matching synthetic analyst examples, the UTC date and the last successful plan. Screening cannot detect every secret a user might type.

For an automated comparison against independent SQL, use the executive QA profile and run `python verify_live.py` from the repository root. This issues potentially billable requests and uses a temporary report library. See [the verification record](EVALUATION.md) for expected coverage.

For a live smoke test ask “Compare spend per buyer in California and Texas for 2024”, “Break that down by month”, “Create a report with next quarter actions”, then “reports”. Use `reset` before asking “Which product IDs lead revenue?” and compare two IDs from the results. Check `.retail/v2/live/events.jsonl` for the dry-run estimate, job ID and completion. Compare totals to a direct aggregate using the same completion, date and category filters. Live figures depend on the evolving public dataset. No automatic switch to fixtures occurs on failure.

## Scope and operating limits

| Area | Implemented contract |
|---|---|
| Data | Reads only `bigquery-public-data.thelook_ecommerce` orders, order_items, products and users. Sales sum completed line prices on completed orders by UTC order creation date. Dates are half-open. Default range is 2000 through 2099. USD is assumed. No tax, margin or shipping adjustment. |
| Metrics | Distinct buyers and orders, units, revenue, spend per buyer and average order value. Counts overlap across product groups. Monthly output shows the latest periods first. Other groups are ranked by metric. Default 10 rows for rankings. Monthly live results expand to 50 by default. Maximum 50 rows. State analysis covers US states and DC. |
| Dialogue | One grouping per turn, optional state and product ID filters. States can also be left out, as in `revenue by state excluding Texas`. The last successful plan carries forward in memory until reset, a failed analysis or exit. Comparisons explain the first two displayed groups. The demo recognizes selected phrases and assumes 2025 for bare quarters. Both modes check for omitted full US state names and common numeric SKU phrases before execution. These checks cannot resolve every paraphrase. Live Gemini handles broader wording. Churn, arbitrary dimensions and product-name lookup are outside the prototype. |
| Privacy | No names, contact data, raw IDs of people, free-text database fields or model-generated prose in reports. Five-buyer minimum per aggregate. Anonymous customer ranks expose rounded totals only for cohorts of ten or more without state or SKU filters. This is suppression, not a formal privacy guarantee. |
| Permissions | The live CLI resolves the OS account against local grants at startup. Legacy RETAIL_USER and RETAIL_CATEGORIES are ignored. SQL filters line items before aggregation. The CLI assumes a trusted machine and operator. Anyone with shell, database file or ADC access can bypass this local boundary. Production requires authenticated server-side enforcement as described in the design. |
| Reports | Explicit report requests save the displayed result. Client X and Y are optional demonstration labels, not customer filters. Literal case-insensitive phrase search or current conversation, 100 matches maximum. Scope changes hide earlier reports. List shows the latest 50. Deletion is permanent at application level. |
| Storage | Separate `.retail/v2/demo` and `.retail/v2/live` directories hold reports.db and events.jsonl. Reports persist across runs. Use OS file permissions and disk encryption. Local telemetry is best effort and excludes prompts, rows, tokens for confirmation and exception messages. No automatic retention job. |
| Cost | Up to two planner calls and two warehouse attempts per turn. Maximum 250,000,000 bytes billed per query. No daily quota in the CLI. Configure a project quota independently. A date filter may leave scan size unchanged on unpartitioned data. |
| Design only | Managed Golden Bucket ingestion, durable preference learning, analyst review, persona publishing, cloud observability and external actions. Seven illustrative trios in [the knowledge directory](knowledge/trios.toml) exercise retrieval in live mode. |

## Implementation map

- [chat.py](chat.py) handles routing, memory, telemetry and bounded recovery.
- [planner.py](planner.py) retrieves examples and calls Gemini, or uses the demo parser.
- [analysis_plan.py](analysis_plan.py) validates the plan and compiles SQL. [bq_client.py](bq_client.py) handles dry runs, billing limits and the demo fixture.
- [render.py](render.py) formats the allowed facts. [library.py](library.py) owns the confirmation transaction.
- [terminal.py](terminal.py) shows results as tables in interactive terminals and plain text elsewhere. [access.py](access.py) resolves the OS account against local grants.
- [test_chat.py](test_chat.py) covers conversation, deletion, recovery and mocked provider contracts. [test_audit.py](test_audit.py) covers profile isolation, report arithmetic and diagnostics. [test_guardrails.py](test_guardrails.py) covers blocked requests and provider failures. [test_dialogue.py](test_dialogue.py) covers navigation and runs the demo CLI. [test_phrasing.py](test_phrasing.py) covers everyday wording.
- [verify_live.py](verify_live.py) compares live answers with [reference.sql](reference.sql). The offline checks do not certify live credentials, model interpretation or public table availability.

## Framework choice and experience

I have 14+ years of software engineering experience, specializing in Python backend development and AI systems. At MEDIATIS AG, I used LangChain and LangGraph to build agents that retrieved internal documentation, selected tools and called backend APIs. I also built FastAPI services and added logging, error tracking and automated tests to diagnose failures in production.

For this CLI, I chose a small Python state machine with Pydantic v2 and the Google Gen AI and BigQuery SDKs. The workflow has a few decisions that need to be easy to audit. Pydantic validates the model's analysis plan, Python applies product permissions when compiling SQL, and a separate library command requires explicit confirmation before deleting reports. Keeping those decisions in Python makes it straightforward to test each one independently.

My hands-on work with this stack includes checking Gemini's plans and BigQuery results against independent SQL. That check caught a ten-row ranking default that dropped two months from a full-year answer. I separated monthly coverage from ranking limits and added a check for all twelve months.
