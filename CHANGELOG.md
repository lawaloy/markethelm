# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

**PyPI and Git today:** releases use tags **`v0.2.x`** (for example **`v0.2.9`**). The canonical Python version in **`setup.cfg`** matches that line; dashboard copies stay in sync via **`scripts/version_sync.py`**.

**Ordering:** sections below are **newest first by release date**.

## [Unreleased]

### Added

- **Closed-pilot sign-up:** `MARKETHELM_PILOT_INVITE_CODE` and/or
  `MARKETHELM_PILOT_ALLOWLIST_EMAILS` limit hosted sign-up; with both set, a
  matching invite code or an allowlisted email is enough. Blocked sign-ups get
  `403`. `GET /api/auth/sign-up` tells the sign-up form whether to show the
  invite code field, without exposing the code or allowlist.
- **Terms re-acceptance:** After `LEGAL_DOCUMENTS_VERSION` changes, signed-in
  hosted users whose stored version is older or missing see a blocking prompt
  until they accept the current Terms and Privacy Policy or sign out.
  `/api/auth/me` reports `requires_terms_reacceptance`, and
  `POST /api/auth/accept-terms` records the acceptance.
- **Railway deployment config:** `.railway/railway.ts` declares hosted staging on
  Railway (managed PostgreSQL, `web`, `alert-worker`, and a `market-collector`
  cron service). `Dockerfile.web` listens on `$PORT` when the platform sets it
  and still defaults to 8000. See
  [Deploying on Railway](docs/DEPLOYMENT.md#deploying-on-railway).

### Not yet shipped

- **Alerts:** Nested compound rules, additional indicators beyond RSI, and SMS/push
  channels (see [docs/PROJECT_STATUS.md](docs/PROJECT_STATUS.md)).
- **Dashboard:** Route-level code splitting, watchlist, keyboard shortcuts (see [docs/PROJECT_STATUS.md](docs/PROJECT_STATUS.md)).
- **Real-time:** WebSocket or streaming-style updates (batch/daily today).
- **Execution:** Broker integration and automated order placement.

## [0.5.1] - 2026-12-16

### Changed

- Repository version metadata aligned with Git tag **`v0.5.1`** / PyPI **`0.5.1`** (automated post-release sync).

### Security

- **Finnhub key out of URLs and logs:** The Finnhub client sends the key in the
  `X-Finnhub-Token` header instead of the `token=` query parameter, and MarketHelm's
  log handlers redact tokens, API keys, passwords, URL credentials and known secret
  environment values in messages and tracebacks.

### Fixed

- **Shared default data directory:** The CLI and the dashboard both store market
  data in `~/.markethelm/data` unless `DATA_DIR` is set, resolved by one helper
  (`markethelm.core.paths.default_data_dir`). The old `./data` default (CLI, and
  the dashboard in a source checkout) is gone. Existing `./data` folders are not
  moved; set `DATA_DIR` or copy them over. Scheduled collection and e2e CI, the
  Docker images and the k8s CronJob set `DATA_DIR` explicitly.
- **Alert history in the shared data directory:** Local alert history
  (`alerts_history.json`: cooldowns and delivery log) now uses the same shared
  default, `~/.markethelm/data` unless `DATA_DIR` is set, instead of the repo or
  install folder's `data/`.
- **Warning about an old `./data` folder:** When the CLI or the dashboard starts
  with `DATA_DIR` unset, the working directory has a `./data` folder holding
  MarketHelm data, and `~/.markethelm/data` is missing or empty, one warning per
  process says where data now lives and gives the copy commands (POSIX and
  Windows PowerShell) or `DATA_DIR=data`. Nothing is moved or read automatically.
- **CLI fails fast without a usable key:** `markethelm` exits with a clear message
  when `FINNHUB_API_KEY` is missing, a placeholder, rejected by Finnhub or
  unreachable, instead of starting a full index run that hangs on retries. The
  README quick start now starts the dashboard and lets the setup guide run the
  first collection, and Fetch New writes to the folder the dashboard reads.
- **`markethelm-web --help`:** Prints usage instead of starting the server;
  `--host`, `--port` and `--reload` override `HOST`, `PORT` and `UVICORN_RELOAD`.
- **Favicon and bundle-root files:** The dashboard ships a MarketHelm favicon
  instead of the missing `/vite.svg`, serves `symbols-catalog.json` from installed
  builds, and returns 404 rather than the SPA page for other missing files.

- **Wheel ships the dashboard:** `pip install markethelm` now includes the built SPA
  (`markethelm/dashboard/static/`); the 0.4.0 wheel served only the API. CI and
  `publish.yml` build the wheel, install it in a fresh virtualenv, and fail unless
  `GET /` serves the dashboard.
- **RSI history on plans without candles:** Finnhub `stock/candle` is a premium
  endpoint. On 401/403 or an access error, RSI skips provider candles for six hours
  with one warning and uses saved `market_bars`; `MARKETHELM_PROVIDER_CANDLES=off`
  disables the request. RSI alerts name their history source.
- **Hosted collection session date:** `collect-market-data` stores bars, projections
  and summaries under the claimed XNYS session date, and freshness checks require it,
  so weekend or east-of-UTC runs no longer file Friday quotes under a weekend key.
- **Dependency automation:** Auto-finish updates a PR that fell behind `main` during
  merge, stops with `automerge-blocked` on conflicts, exits early while required
  workflows still run, and retries when GitHub reports the base branch moved.
- **Dependency audits:** Patched `cross-spawn` (ESLint tooling) and DOMPurify
  (dashboard) lockfile resolutions that blocked CI.

- **README on PyPI:** Use absolute GitHub links and raw image URLs in the README so
  the package description renders on PyPI and TestPyPI.
- **RSI history after CSV cutover:** `load_symbol_closes` reads durable
  `market_bars` when Finnhub candles are missing, so RSI and compound alerts
  still evaluate from saved quotes instead of a dead `daily_data_*.csv` path.
- **Projection horizons:** Anchor premarket and intraday forecasts to the last
  completed XNYS session, retain projection-only archive counts, and return the
  newest samples when backtest output is limited.
- **Windows alert settings:** Use unique temporary files and retry atomic `.env`
  replacement when a short-lived file lock interrupts a settings save.

### Changed

- **Single `markethelm` package:** `src/` moved to `markethelm/` and
  `dashboard/backend/` to `markethelm/dashboard/`, so installs no longer add generic
  top-level `src` and `dashboard` packages. Imports are `markethelm.*` (for example
  `markethelm.cli.commands`, `markethelm.dashboard.main:app`); there are no aliases
  for the old paths.
- **Dependabot:** Weekly grouped updates (one pip PR for both manifests) instead of
  daily runs.
- **Manual publish is TestPyPI-only:** A manual run of `publish.yml` has no environment choice and
  publishes a unique dev version (`scripts/dev_version.py`, next patch plus `.dev<run number>`, for
  example `0.3.8.dev42`) to TestPyPI, so each test adds a new version. PyPI is reached only by a
  release from Create Release, including urgent fixes, which still go TestPyPI first. Run titles read
  `Publish v0.3.8: TestPyPI then PyPI` for releases and `Publish to TestPyPI only` for manual runs.
- **Release publishing:** Releases publish to TestPyPI first; PyPI publishes only after
  the TestPyPI job succeeds.
- **Renamed to `markethelm`** (repository `lawaloy/markethelm`): Python distribution, console
  scripts (`markethelm`, `markethelm-web`), environment variables (`MARKETHELM_*`, including `MARKETHELM_CONFIG`, for the config path override), user config
  folder (`~/.markethelm`), log file prefix, Docker/Kubernetes names, npm package names and docs.
- **Daily quotes leave CSV:** `save_daily_data` / dashboard loaders / backtests
  read and write only `market_bars` (hosted DB or `DATA_DIR/market_bars.sqlite`).
  `daily_data_*.csv` is no longer written or used as a fallback.
- **Legacy CSV price-history fallback removed:** RSI close history now comes only
  from provider candles and durable `market_bars`; leftover `daily_data_*.csv`
  files are no longer read. Import them with `scripts/backfill_market_data.py`.
  When both sources are empty, RSI rules do not trigger and a warning is logged.
  The unused `DataLoader._get_latest_file` helper and the dated-file pattern in
  backtesting were deleted.
- **Projections and summaries leave files:** `save_projections` / `save_summary`
  and dashboard loaders use durable `projections` and `daily_summaries` tables
  (migration 7 / same sidecar). `projections_*.csv` and `summary_*.json` are no
  longer written or served; optional Markdown reports remain file-only.

### Added

- **Draft legal pages:** `/terms` and `/privacy` render draft Terms of Service and
  a Privacy Policy with operator details from `MARKETHELM_OPERATOR_*` settings
  (placeholders until set), linked from the footer. Hosted sign-up requires
  accepting them; schema migration 11 records the accepted version and time.
  The text is not legal advice and needs review before launch.
- **First-run setup guide:** An empty dashboard walks through the data source
  (Finnhub key, saved from the UI in local mode), the first collection with
  progress and errors, and a first price watch. It works in local and account
  mode, can be skipped and reopened, and keeps its state in
  `~/.markethelm/onboarding.json` or schema migration 12.
- **Projection evidence archive:** `markethelm.evidence` and
  `scripts/evidence_archive.py` store checksummed, manifest-chained evidence
  snapshots on local disk or S3-compatible storage (`pip install "markethelm[s3]"`)
  and import the existing Actions artifact chain. The scheduled workflow keeps
  artifacts by default and uses the store once `MARKETHELM_EVIDENCE_BUCKET` is set
  ([DEPLOYMENT.md](docs/DEPLOYMENT.md#projection-evidence-archive)).

- **Paper-trading risk decisions:** Fail-closed risk checks for proposed paper
  trades with account-scoped state, persisted decision history and an authenticated
  read-only API. Paper accounts are disabled by default; there is no order or broker path.
- **Disclaimers:** "Not investment advice" in the README, a persistent dashboard
  footer, the sign-up form, and alert emails and Slack/Discord messages.
- **Data provider decision record:** [docs/DATA_PROVIDERS.md](docs/DATA_PROVIDERS.md)
  summarizes Finnhub's terms and the options; the decision is pending.
- **Forecast test coverage:** Locked prospective scoring, ledger input validation,
  due-outcome collection on failed screens, and collector misconfiguration checks.
- **Market bars:** Durable daily quote storage via schema migration 6 when
  `MARKETHELM_DATABASE_URL` is set, otherwise `DATA_DIR/market_bars.sqlite`.
- **Projections / summaries store:** Schema migration 7 adds `projections` and
  `daily_summaries` beside market bars in the hosted DB or sidecar sqlite.
- **Alert depth:** RSI(14) threshold watches, shallow AND/OR compound conditions
  (price + RSI in Helmtower), provider candle history for RSI
  (`market_bars` fallback), and
  hosted symbol-queue evaluation for single-symbol technical/compound rules.
- **Projection baseline:** A versioned, synthetic scenario matrix, golden report,
  verification command, and regression gate for projection-evaluator semantics.
- **Projection validation:** XNYS trading-session targets plus a shared CLI, API,
  and dashboard evaluator with error, direction, target-band, data-coverage,
  confidence, and cohort metrics.
- **Alerts product:** Helmtower configuration, live quote picker, test sends,
  looping and database-backed workers, retry/backoff, and delivery history.
- **Notification channels:** SMTP, SendGrid, and Mailgun email plus generic, Slack,
  and Discord webhooks.
- **Hosted accounts:** Registration, sessions, tenant-isolated alerts, email
  verification, password reset/change, logout/session invalidation, and account
  deletion.
- **Hosted persistence and operations:** SQLite/PostgreSQL storage, versioned
  migrations, worker jobs, shared rate limiting, liveness/readiness/worker health,
  and metrics.

## [0.5.0] - 2026-12-05

### Changed

- Repository version metadata aligned with Git tag **`v0.5.0`** / PyPI **`0.5.0`** (automated post-release sync).

## [0.4.0] - 2026-11-06

### Added

- **Scheduled hosted collection:** `markethelm collect-market-data` (one-shot or
  supervised loop) collects after the XNYS close with retry limits, run leases and
  restart recovery; `/health/market-data` and `--check` report stale data.
- **Immutable forecast ledger:** Each live forecast, its inputs, model version and
  protocol are recorded append-only (schema migration 9) next to unchanged-price and
  direction benchmarks; `markethelm forecasts report|score` scores exact-session outcomes.
- **Shadow ridge model:** `ridge-return-v1`, a frozen ridge return candidate, runs
  alongside live forecasts for evidence only; the active heuristic is unchanged.
- **Calibration benchmarks:** Frozen temporal calibration studies compare
  projections with reference forecasts (`scripts/projection_baseline.py validate`).

### Changed

- Repository version metadata aligned with Git tag **`v0.4.0`** / PyPI **`0.4.0`** (automated post-release sync).

## [0.3.7] - 2026-10-05

### Changed

- Repository version metadata aligned with Git tag **`v0.3.7`** / PyPI **`0.3.7`** (automated post-release sync).

## [0.3.6] - 2026-09-23

### Changed

- Repository version metadata aligned with Git tag **`v0.3.6`** / PyPI **`0.3.6`** (automated post-release sync).

## [0.3.5] - 2026-09-02

### Changed

- Repository version metadata aligned with Git tag **`v0.3.5`** / PyPI **`0.3.5`** (automated post-release sync).

## [0.3.4] - 2026-08-21

### Changed

- Repository version metadata aligned with Git tag **`v0.3.4`** / PyPI **`0.3.4`** (automated post-release sync).

## [0.3.3] - 2026-08-11

### Changed

- Repository version metadata aligned with Git tag **`v0.3.3`** / PyPI **`0.3.3`** (automated post-release sync).

## [0.3.2] - 2026-07-29

### Changed

- Repository version metadata aligned with Git tag **`v0.3.2`** / PyPI **`0.3.2`** (automated post-release sync).

## [0.2.16] - 2026-05-21

### Changed

- Repository version metadata aligned with Git tag **`v0.2.16`** / PyPI **`0.2.16`** (automated post-release sync).

## [0.2.15] - 2026-05-21

### Changed

- Repository version metadata aligned with Git tag **`v0.2.15`** / PyPI **`0.2.15`** (automated post-release sync).

## [0.2.14] - 2026-04-12

### Changed

- Repository version metadata aligned with Git tag **`v0.2.14`** / PyPI **`0.2.14`** (automated post-release sync).

## [0.2.9] - 2026-04-12

### Changed

- Aligned repository version metadata with Git tag **`v0.2.9`** / PyPI **`0.2.9`**: `setup.cfg`, `dashboard/frontend/package.json`, `package-lock.json` (root), `dashboard/backend/main.py`.

## [0.2.8] - 2026-04-11

### Documentation

- Synced the documentation set with shipped historical trends, projection
  accuracy, and the alerting behavior available at that release.
- Aligned package metadata with the **`v0.2.*`** release tag line (follows **`v0.2.7`**).

## [0.3.1] - 2026-02-10

### Added

- **Dashboard Dark Mode**: Theme toggle with system preference detection and localStorage persistence
- **Dashboard Export**: CSV/PNG/PDF export for dashboard, stock table, and summary with clear labels per export target
- **Enhanced Mobile Layout**: Responsive design with horizontal scroll for stock tables

### Changed

- **Data Loader**: Uses date in filename (YYYY-MM-DD) instead of file mtime for latest data on startup and refresh
- **Header Layout**: Theme toggle moved to far right

## [0.3.0] - 2026-01-14

### Added

- **Web Dashboard**: Modern, interactive dashboard for visualizing stock data and projections
  - Real-time market overview with KPI cards (stocks tracked, confidence, expected move)
  - Interactive bar chart for top gainers/losers
  - Pie chart for recommendation distribution
  - Filterable and sortable stock table with pagination
  - STRONG BUY opportunities section highlighting best trades
  - Stock detail modal with projections, confidence, risk assessment
  - Search and filter functionality
  - Mobile-responsive design
- **FastAPI Backend**:
  - `/api/market/overview` - Market statistics and index breakdown
  - `/api/market/movers` - Top gainers and losers
  - `/api/projections/summary` - Projections overview and sentiment
  - `/api/projections/opportunities` - Filtered buy/sell opportunities
  - `/api/stocks/{symbol}` - Detailed stock information
  - `/api/stocks/{symbol}/historical` - Historical price data
  - Auto-generated API documentation (Swagger/ReDoc)
  - CORS support for local development
  - Data caching and optimization
- **React Frontend**:
  - TypeScript for type safety
  - TailwindCSS for modern styling
  - Recharts for data visualization
  - Headless UI for accessible modals
  - Custom hooks for data fetching
  - Responsive design for all screen sizes
- **Developer Tools**:
  - Startup scripts for Windows (`.bat`) and Unix (`.sh`)
  - Comprehensive dashboard documentation
  - Vite for fast development and builds

### Changed

- Updated main README with dashboard quick start
- Enhanced project structure with dashboard folder

## [0.2.0] - 2026-01-07

### Added

- **Stock Projection System**: Comprehensive 5-day price projection and recommendation engine
  - Technical analysis with momentum and volatility calculations
  - Bullish/bearish trend classification
  - Price targets (high/mid/low) with confidence scores
  - Risk assessment (Low/Medium/High)
  - Actionable recommendations (STRONG BUY to STRONG SELL)
- **Markdown Report Generation**: Human-readable projection reports for product teams
- **Projection CLI Display**: Enhanced console output with top buy/sell opportunities
- **Comprehensive Test Suite**: Unit tests for projection system
- **Documentation**: Technical documentation for stock projections feature
- **Markdown Linting**: Automated quality assurance for all markdown files

### Changed

- Enhanced data storage to support projection data in CSV and Markdown formats
- Updated workflow to integrate projection generation
- Made OpenAI dependency optional (moved to extras_require)

### Fixed

- Various markdown linting issues across documentation files

## [0.1.0] - 2026-01-02

### Added

- Initial release
- Stock screening for S&P 500 and NASDAQ-100
- Real-time data fetching via Finnhub API
- Daily market analysis with top gainers/losers
- Index comparison (SPY, QQQ)
- CSV and JSON data export
- Optional AI-powered summaries (OpenAI integration)
- Command-line interface
- Docker support
- Kubernetes CronJob configuration
- GitHub Actions for daily automated runs
- Comprehensive logging system
