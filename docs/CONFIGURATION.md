# Configuration

Edit JSON files under `config/` to control which stocks are screened and how they are filtered.

---

<a id="indices-to-track"></a>
<details open>
<summary><b>Indices to track</b></summary>

Edit `config/exchanges.json`:

```json
{
  "indices_to_track": ["S&P 500", "NASDAQ-100"]
}
```

---

</details>

<a id="screening-filters"></a>
<details>
<summary><b>Screening filters</b></summary>

Edit `config/filters.json`:

```json
{
  "volume_threshold": 1000000,
  "price_min": 5.0,
  "price_max": 500.0,
  "min_daily_change_pct": 2.0,
  "market_cap_min": 1000000000,
  "top_n": 20
}
```

| Field                     | Purpose                                  |
| ------------------------- | ---------------------------------------- |
| `volume_threshold`        | Minimum daily volume                     |
| `price_min` / `price_max` | Acceptable price range                   |
| `min_daily_change_pct`    | Minimum % move (filters quiet stocks)    |
| `market_cap_min`          | Minimum market cap (e.g. $1B)            |
| `top_n`                   | How many stocks to track after screening |

**Tip:** Lower `top_n` to run faster (default effective target is ~20 for ~4 minute runs on the free tier).

---

</details>

<a id="performance-tips"></a>
<details>
<summary><b>Performance tips</b></summary>

<a id="run-faster"></a>
<details>
<summary><b>Run faster</b></summary>

- **Lower `top_n`**: currently optimized around 20.
- **Track fewer indices**: remove one from `config/exchanges.json`.
- **Upgrade API tier**: paid Finnhub plans allow more calls per minute.

</details>

<a id="run-cheaper"></a>
<details>
<summary><b>Run cheaper</b></summary>

- Stay on the free tier (60 calls/min).
- Run once per day when using a scheduler.
- Use Docker for a consistent, lightweight deployment; see [DEPLOYMENT.md](DEPLOYMENT.md).

---

</details>

</details>

<a id="optional-ai-summaries"></a>
<details>
<summary><b>Optional AI summaries</b></summary>

Without `OPENAI_API_KEY`, MarketHelm generates a template-based summary. To use
the optional OpenAI summarizer:

1. Install the AI extra:

   ```bash
   pip install 'markethelm[ai]'
   ```

2. Add the key to `.env` or the process environment:

   ```text
   FINNHUB_API_KEY=your-finnhub-key
   OPENAI_API_KEY=your-openai-key
   ```

3. Run the tracker normally. The summarizer falls back safely when the optional
   package or API call is unavailable.

The current model and prompt are defined in `markethelm/analysis/ai_summarizer.py`.
Review provider pricing and model availability before enabling this in a scheduled
or hosted environment.

---

</details>

<a id="rsi-close-history"></a>
<details>
<summary><b>RSI close history</b></summary>

RSI rules need about 15+ daily closes per symbol. MarketHelm tries Finnhub
`stock/candle` daily bars first, then the closes it saved itself in
`market_bars` (one per collected session). Whether your Finnhub plan includes
candles is plan-dependent; see [DATA_PROVIDERS.md](DATA_PROVIDERS.md).

- When Finnhub answers 401/403 or an access error, candles are skipped for six
  hours and one warning is logged, so alerts keep working from `market_bars`
  without spending the 60 calls/minute budget on a request that cannot succeed.
- `MARKETHELM_PROVIDER_CANDLES=off` never calls the candle endpoint (default `auto`).
- RSI alert emails and Slack/Discord messages include an `RSI history` line
  (`provider daily candles` or `saved daily bars`), and webhook JSON carries
  `history_sources`.
- With only `market_bars`, RSI needs enough collected sessions; import older
  snapshots with `scripts/backfill_market_data.py`.

---

</details>

<a id="custom-market-data-providers"></a>
<details>
<summary><b>Custom market-data providers</b></summary>

See [DATA_PROVIDERS.md](DATA_PROVIDERS.md) for Finnhub's licensing terms and
the pending provider decision. The Finnhub boundary lives in `markethelm/services/api_client.py`. A replacement provider
should preserve the existing client contract or be introduced behind an adapter so
screening and workflow code do not become provider-specific. It must also define
authentication, quotas, retry behavior, response normalization, and tests.

---

</details>

<a id="legal-pages"></a>
<details>
<summary><b>Terms of Service and Privacy Policy</b></summary>

The dashboard serves `/terms` and `/privacy` from `markethelm/legal/terms.md` and
`privacy.md`. Both are **drafts that need legal review** before customers rely on them.
Operator details are never invented; set them in the environment, or they render as
visible placeholders such as `[Operator name]`:

| Setting                             | Fills in                                    |
| ----------------------------------- | ------------------------------------------- |
| `MARKETHELM_OPERATOR_NAME`          | Who runs the service ("we")                 |
| `MARKETHELM_OPERATOR_CONTACT_EMAIL` | Contact for legal and privacy requests      |
| `MARKETHELM_OPERATOR_JURISDICTION`  | Governing law, for example "the State of X" |
| `MARKETHELM_LOG_RETENTION`          | How long logs and backups are kept          |

Hosted sign-up requires ticking "I agree to the Terms of Service and Privacy Policy".
The account stores `terms_accepted_at` and `terms_version` (migration 11). When the
text changes in substance, bump `LEGAL_DOCUMENTS_VERSION` in `markethelm/legal/__init__.py`;
the `-draft` suffix drives the draft banner. Accounts created before migration 11 keep
`NULL` acceptance rather than a backfilled consent.

After a bump, signed-in hosted users whose stored `terms_version` differs (or is
`NULL`) see a blocking prompt until they accept the new version or sign out.
`GET /api/auth/me` reports `current_terms_version` and
`requires_terms_reacceptance`; `POST /api/auth/accept-terms` records the acceptance.
Local single-user mode has no accounts and is unaffected.

---

</details>

## Related

- [USAGE.md](USAGE.md): how to run the tracker
- [ARCHITECTURE.md](ARCHITECTURE.md): how screening and rate limiting work
- [DEPLOYMENT.md](DEPLOYMENT.md): production environment and secrets
- [LOGGING.md](LOGGING.md): console verbosity, log files, and browser logging

## Hosted daily collection

See [scheduled market data](DEPLOYMENT.md#scheduled-market-data) for the opt-in
`markethelm collect-market-data` service, retry/coverage settings, and freshness
probe. It shares the hosted database with the API and alert worker.
