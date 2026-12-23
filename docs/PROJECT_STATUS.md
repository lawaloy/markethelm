# Project status and roadmap

**Capability inventory reviewed:** 2026-11-03 (first frozen shadow model)

**Roadmap updated:** 2026-12-22 (provider-independent quote-batch replay)

This is the authoritative inventory of what MarketHelm currently ships, what is
covered by automated tests, and what remains unfinished. Deployment instructions
live in [DEPLOYMENT.md](DEPLOYMENT.md); design documents describe longer-term ideas
and should not be read as implementation claims.

<a id="product-direction"></a>
<details open>
<summary><b>Product direction</b></summary>

MarketHelm is building a market intelligence product that takes users from market
observation to informed decisions and, eventually, controlled execution.

**Mission:** Turn market data into explainable insight that helps people evaluate
opportunities and make informed decisions.

**Vision:** A hosted platform where users sign up, choose what to follow, receive
explained recommendations and private alerts, and eventually execute trades
within defined risk limits and with an audit trail. Users manage preferences in
the UI; the platform operates data providers and notification delivery.

**Product goals:**

1. **Monitor:** Build reliable market context from saved data and, in a later
   phase, live quotes.
2. **Interpret:** Explain signals and uncertainty. Develop richer inference with
   ML, fundamentals, and news context as future extensions to today's technical
   heuristics and optional AI briefs.
3. **Suggest and validate:** Present reasoned outlooks, recommendations, and
   alerts; measure projections against real outcomes before changing scoring.
4. **Act:** Build an autonomous loop that monitors markets, analyzes signals,
   proposes decisions, and first executes simulated trades. Broker execution
   follows only with independent risk limits, reconciliation, and an audit trail.
5. **Serve many users:** Make accounts, private preferences, and reliable delivery
   available through a hosted product, with local operation supported for
   development and self-hosting.

The current implementation provides screening, heuristic five-session
projections, optional AI briefs, historical outcome tracking, accounts, and
per-user alerts through a Python core and React dashboard. The capability matrix
below and the ordered work sections distinguish shipped behavior from the goals.

The repository supports two operating modes:

- **Local/self-hosted mode:** market data uses `DATA_DIR/market_bars.sqlite`,
  while alert preferences remain file based.
- **Hosted multi-user mode:** shared market data, accounts, sessions, per-user
  alert settings, jobs, and delivery history use SQLite or PostgreSQL.

Autonomous decisions and automated broker execution are future directions, not
current capabilities. Their runtime is expected to run repeatedly during market
hours or react to events, separate from the once-per-session projection-evidence
collector. MarketHelm does not provide investment, legal, or tax advice.

</details>

<a id="status-definitions"></a>
<details>
<summary><b>Status definitions</b></summary>

| Label                                        | Meaning                                                                                                        |
| -------------------------------------------- | -------------------------------------------------------------------------------------------------------------- |
| **Shipped and tested**                       | Implemented with automated coverage in this repository                                                         |
| **Shipped; operational verification needed** | Implemented and tested in isolation, but requires a real provider or hosted environment to validate end to end |
| **Partial**                                  | A useful first version exists, with material scope still open                                                  |
| **Not implemented**                          | Design or roadmap only                                                                                         |

Automated coverage does not mean every production integration has been exercised.
For example, tests mock Finnhub and notification providers; managed PostgreSQL,
real email delivery, DNS, TLS, backups, and restore procedures require staging.

</details>

<a id="current-capability-matrix"></a>
<details open>
<summary><b>Current capability matrix</b></summary>

| Area                          | Status                                       | What exists                                                                                                                                                                                           | Important remaining work                                                                                                 |
| ----------------------------- | -------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------ |
| CLI and daily tracker         | **Shipped and tested**                       | Index screening, quote/profile fetch, analysis, projections, durable `market_bars` storage with optional Markdown reports, and service-boundary resilience coverage                                   | Live Finnhub smoke testing and full-market run reliability                                                               |
| Web dashboard                 | **Shipped and tested**                       | Overview, movers, stock detail, summaries, historical trends, accuracy, refresh controls, exports, dark mode, and a first-run setup guide (data source, first collection, first watch)                | Route-level code splitting, saved views/watchlists, keyboard shortcuts, performance/accessibility passes                 |
| Projection model              | **Partial**                                  | Five-session XNYS heuristic, immutable forward evaluation, a frozen ridge return shadow candidate, and deterministic retrospective diagnostics                                                        | Qualified out-of-sample baselines, evidence-led calibration changes, fundamentals/news/ML                                |
| Historical accuracy           | **Partial**                                  | CLI, API, and dashboard share exact-session metrics; a committed scenario matrix and golden report protect evaluator semantics                                                                        | Preserve qualified real-data baselines; add risk-adjusted and longer-horizon views                                       |
| Alerts                        | **Shipped and tested**                       | Price, RSI, and shallow compound rules, screening match, cooldowns, log/webhook/email delivery, retries, scheduled worker, delivery history, Helmtower UI                                             | Nested compounds and additional indicators; SMS/push; real-provider staging tests                                        |
| Accounts and tenant isolation | **Shipped and tested**                       | Registration with recorded terms acceptance, login/logout, bearer sessions, email verification, password reset/change, account deletion, per-user alert data                                          | Legal review of the draft terms and privacy policy, account export, support tooling                                      |
| Hosted persistence            | **Shipped; operational verification needed** | SQLite/PostgreSQL adapter, versioned migrations (incl. `market_bars`), durable dashboard/alert reads, legacy snapshot backfill, queue/orchestrator, and automated container backup/restore drills     | Run and verify the legacy backfill per environment; managed PostgreSQL snapshot/PITR, pooling/TLS, and failover sign-off |
| Production controls           | **Shipped; operational verification needed** | Rate limiting, trusted-proxy handling, health/metrics, ingress/tenant acceptance, bounded capacity baseline, retention and incident runbooks                                                          | Connect a real staging ingress/provider/monitor and record external sign-off evidence                                    |
| Autonomous trading            | **Not implemented**                          | Account-scoped risk decisions, paper fills and reconciliation, read-only account activity, audited decision cycles, and saved quote-batch replay exist; no timed autonomous loop or broker connection | Live intraday provider, versioned strategy, hosted loop validation, broker integration                                   |

</details>

<a id="hosted-alerts-and-accounts"></a>
<details>
<summary><b>Hosted alerts and accounts</b></summary>

The hosted foundation is implemented. When `MARKETHELM_DATABASE_URL` is set,
alert routes require authentication and scope configuration, watches, jobs, and
delivery history to the signed-in user. The account lifecycle includes:

- registration, login, current-user lookup, and logout;
- optional email-verification enforcement;
- verification and password-reset email flows;
- password change with session invalidation; and
- account deletion.

The database-backed worker evaluates enabled watches across users and records
per-channel outcomes. SMTP, SendGrid, and Mailgun are supported for platform email;
generic, Slack, and Discord webhook formats are supported. Retry/backoff is
configurable with `ALERT_DELIVERY_*` environment variables.

Local mode remains intentionally supported. Without `MARKETHELM_DATABASE_URL`,
Helmtower and the alert CLI use the operator's `alerts.json` file and environment
credentials. End users of a hosted deployment do not provide SMTP credentials.

See [ARCHITECTURE.md](ARCHITECTURE.md) for component boundaries and
[DEPLOYMENT.md](DEPLOYMENT.md) for hosted configuration.

</details>

<a id="test-posture-and-known-verification-gaps"></a>
<details>
<summary><b>Test posture and known verification gaps</b></summary>

The repository has broad Python and frontend unit/integration coverage, including
auth lifecycle, tenant isolation, storage migrations, worker orchestration,
delivery history, rate limits, security boundaries, API routes, UI flows, and a
local HTTP provider harness that exercises tracker throttling, malformed JSON,
connection loss, timeouts, partial success, total failure, persistence, and
backtest ingestion. CI also defines PostgreSQL 16 integration, browser smoke, and
full container staging-readiness gates.

The following should not be inferred from those tests:

- live Finnhub availability, quota behavior, or full-market run reliability;
- successful delivery through production SendGrid, Mailgun, SMTP, Slack, or Discord;
- managed PostgreSQL backup, restore, failover, pooling, and TLS behavior;
- production ingress/proxy correctness and sustained-load capacity;
- complete cross-browser, mobile-device, accessibility, and performance coverage; or
- financial validity of the projection heuristic.

These are the highest-value testing gaps because they cross system boundaries that
unit tests and container-only integration tests cannot fully reproduce.

</details>

<a id="recommended-next-work"></a>
<details>
<summary><b>Recommended next work</b></summary>

1. **Customer-ready hosted pilot:** choose and provision the hosting, managed
   database, ingress, email, and monitoring providers. Deploy the product and
   complete the [external staging execution TODO](DEPLOYMENT.md#external-staging-execution-todo),
   including real account, market-data, alert-delivery, backup/restore, and
   monitoring checks. Verify the legacy market snapshot backfill only in an
   environment that actually has legacy data. This milestone needs environments
   and provider access that have not yet been set up; repository tests alone
   cannot establish customer readiness. Groundwork that needs no host is in
   place: draft [Terms of Service and Privacy Policy](CONFIGURATION.md#legal-pages)
   pages with operator placeholders and acceptance at sign-up, the first-run
   setup guide, and a [durable evidence archive](DEPLOYMENT.md#projection-evidence-archive)
   that is waiting on a bucket. The legal text still needs review and operator details.
2. **Projection validation (in parallel):** the weekday post-close workflow preserves a
   cumulative forward archive and its qualification report, as expiring Actions
   artifacts until an evidence bucket is configured. Keep collecting exact
   target closes until `projection_baseline.py assess` passes and the workflow
   emits a hashed observed baseline. New snapshots retain quote-session
   provenance; legacy filename-dated closes are excluded from qualification. Do
   not change confidence scoring until adequately sized cohorts demonstrate
   stable bias; the committed synthetic baseline validates evaluator behavior
   only. Frozen temporal benchmark/calibration reports now accompany each archive
   and qualified capture; the initial real-data study remains research-only and
   does not justify promoting the current heuristic or calibration candidate.
   Live runs now append immutable versioned forecasts and paired benchmarks; new
   exact-session outcomes are scored once and reported by model/origin session.
   Keep this prospective cohort separate from imported historical projections;
   see [the frozen forward protocol](FORWARD_FORECASTS.md).
   The first [ridge return shadow candidate](SHADOW_MODEL.md) is implemented with a frozen offline artifact. Its retrospective error improvement is below the 5% review floor; fresh paired prospective evidence is pending and the active heuristic is unchanged.
3. **Autonomous paper trading (next product capability):** build the intraday
   market-data, decision, risk, simulated-order, position, and audit path in the
   hosted product. Use local replay to test failures and reproduce decisions,
   then verify the complete loop with a permitted provider and simulated accounts
   in the hosted environment. See
   [Autonomous trading milestones](#autonomous-trading-milestones).
4. **Alert depth:** extend beyond RSI and shallow compounds (more indicators,
   nested rules); consider SMS/push only after hosted email is proven reliable.
5. **Dashboard quality:** code-split routes, run accessibility/performance audits,
   and decide whether saved watchlists/views belong in the product.

</details>

<a id="live-prices-roadmap"></a>
<details>
<summary><b>Live prices roadmap</b></summary>

**Status: planned, not implemented.** Quotes and dashboard data are batch/refresh
based today. "Fetch New" starts a background tracker run, and quotes shown in the UI come from the last saved run. Live prices are a long-term product goal; this
section records the intended order of work. It is a plan, not an implementation claim.

<a id="principles"></a>
<details>
<summary><b>Principles</b></summary>

- Keep batch projections and saved quotes as the reliable fallback. Live prices
  layer on top and must degrade to the latest saved quote when the feed is down.
- Keep the provider behind the existing boundary in `markethelm/services/api_client.py` so
  the data source can change without touching the dashboard or alert rules.
- Hosted mode (shared database, per-user alerts) is the target. Local file mode
  stays supported for development but is not the customer path.

</details>

<a id="proposed-phases"></a>
<details>
<summary><b>Proposed phases</b></summary>

1. **Use the durable market store.** Daily bars, projections, and summaries
   already write to the app database or `DATA_DIR/market_bars.sqlite`; runtime
   reads no longer fall back to CSV. Verify legacy backfill separately when each
   hosted environment is available.
2. **Choose and validate a live-quote provider.** Confirm that the chosen plan
   allows the needed symbol count, update rate, and redistribution to end users.
   Open question: whether the current Finnhub plan is sufficient or another
   provider is required. Finnhub's terms and the options are in
   [DATA_PROVIDERS.md](DATA_PROVIDERS.md); the decision is pending.
3. **Add a quote service in the backend.** A long-running component that holds the
   provider connection, normalizes ticks, and writes the latest quote and intraday
   bars to the shared store. Open question: whether it runs inside the existing
   worker process or as its own service.
4. **Deliver live quotes to the dashboard.** Add a push or short-interval polling
   endpoint (WebSocket or server-sent events), show a "Live" or "Delayed" state with
   the quote time, and fall back to the latest saved quote whenever the feed is unavailable.
5. **Make alerts react to live quotes.** The alert worker evaluates on a schedule
   today. Extend price rules to evaluate against the latest live quote while
   keeping cooldowns and delivery retries, and do not change RSI/compound semantics
   until intraday bars are available.
6. **Operational readiness.** Rate limits and per-tenant fan-out limits,
   reconnect/backoff behavior, market-hours handling for XNYS sessions, metrics and
   health checks for feed lag, and staging verification against the real provider.

</details>

<a id="not-in-scope-for-this-roadmap"></a>
<details>
<summary><b>Not in scope for this roadmap</b></summary>

- Autonomous trading and broker execution (see
  [Autonomous trading milestones](#autonomous-trading-milestones)). They depend on
  reliable market data and need a separate risk, execution, and audit design.
- Changing projection or confidence scoring. Projections stay batch-based and
  evidence-led.

</details>

</details>

<a id="autonomous-trading-milestones"></a>
<details open>
<summary><b>Autonomous trading milestones</b></summary>

**Status: account-scoped risk checks, paper fills, audited decision cycles, and observation-only quote replay implemented; timed autonomous loop not implemented.**
The goal is a system that monitors, analyzes, decides, and eventually trades on
a user's behalf more than once per day. Existing daily projections can inform a
decision but are not, by themselves, validated trade signals. This loop must
not depend on an AI-generated summary or an unqualified projection being available.

1. **Intraday market data.** Choose a provider whose plan permits the required
   update rate, symbol count, and hosted use. Ingest timestamped quotes into the
   shared store, detect stale or missing data, and respect market hours. Save
   enough events to replay decisions and test failures during development.
   Provider-independent quote batches now preserve timestamped snapshots with
   stable IDs in the application database. This is a storage boundary; it does
   not ingest a live feed or update the customer dashboard.
2. **Hosted autonomous paper-trading loop.** Run an orchestrator repeatedly
   during market hours. Strategy agents or deterministic strategies analyze
   current and saved data and emit structured proposals with
   evidence, uncertainty, and versioned inputs. A portfolio decision component
   combines proposals with positions and user settings. An independent,
   deterministic risk gate checks data freshness, buying power, exposure and
   loss limits, duplicate orders, and a kill switch. Simulate accepted orders,
   reconcile fills and positions, and persist every proposal, rejection, order,
   fill, and reason. Exercise the logic with local replay, then verify the same
   path end to end in a hosted environment with a permitted intraday provider
   and simulated accounts. Risk checks now read account-scoped paper state and
   persist decisions, with protected read-only decision, portfolio, and recent
   order/fill history APIs. New accounts are
   disabled by default. Trusted backend code can fund a fresh paper account,
   enable its controls, and submit an immediate-fill simulated order. Each fill
   uses the supplied reference price with no slippage or fees. Cash, positions,
   average cost, and realized loss are checked against the fill ledger before
   another order; mismatches stop execution. There is no customer order API,
   scheduled intraday runner, or hosted provider validation yet. The
   provider-independent decision cycle accepts timestamped quote observations
   and a versioned strategy intent with evidence and an uncertainty note.
   Its default mode records evidence without trading; paper mode passes the
   intent through the existing risk and fill service. Cycle IDs make retries
   idempotent, including recovery after a fill but before cycle completion.
   Saved quote batches can be replayed in event-time order through a
   caller-supplied versioned strategy. Replay records observations only and
   cannot mutate a paper portfolio. This is an orchestration boundary, not a
   validated strategy or live feed.
   No real order is sent in this milestone.
3. **Evaluate the paper system.** Measure outcomes after costs and slippage,
   compare against simple baselines, and test failure cases such as feed loss,
   retries, restarts, duplicate events, and risk-limit breaches. Keep strategy
   versions and results reproducible. Promote a strategy only after predefined
   evidence and operational criteria are met.
4. **Broker sandbox.** Add one broker adapter behind the same order and risk
   boundaries. Test authorization, idempotent submission, partial fills,
   cancellations, broker reconciliation, and recovery from ambiguous outcomes.
   Confirm provider, security, and applicable regulatory requirements before
   production use.
5. **Limited live execution.** Enable only through explicit user authorization
   and bounded account-level limits, with monitoring, alerts, a kill switch, and
   an auditable record of decisions and broker outcomes. Expand frequency,
   symbols, and capital only after live operational evidence supports it.

The strategy agent may propose an action; it cannot bypass the risk gate or
submit directly to a broker. Replay is a test method, not a customer-facing
milestone or evidence that the hosted product is ready. Each phase needs tests
and recorded evidence before the next phase begins.

</details>

<a id="explicitly-deferred"></a>
<details>
<summary><b>Explicitly deferred</b></summary>

| Item                               | Reason                                                                        |
| ---------------------------------- | ----------------------------------------------------------------------------- |
| Nested compound / extra indicators | RSI + shallow AND/OR cover the first technical slice; deeper nesting deferred |
| SMS and push notifications         | Email/webhook production operation should be proven first                     |
| International exchanges            | Current screening is centered on S&P 500 and NASDAQ-100                       |
| ML/fundamental/news projections    | Current projection engine is intentionally heuristic                          |

</details>

<a id="keeping-this-document-current"></a>
<details>
<summary><b>Keeping this document current</b></summary>

- Update the date and capability matrix after meaningful behavior changes.
- Distinguish code completion from real-environment operational verification.
- Link roadmap references here instead of maintaining conflicting status lists.
- Keep release-specific history in [CHANGELOG.md](../CHANGELOG.md).

</details>

## Related documentation

- [Deployment and persistence](DEPLOYMENT.md)
- [Dashboard guide](../dashboard/README.md)
- [Architecture](ARCHITECTURE.md)
- [Contributing](../CONTRIBUTING.md)
