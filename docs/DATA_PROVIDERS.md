# Market data providers

**Decision: pending owner.** This page records what Finnhub's own pages say,
the options, and a recommendation. Nothing here is a decision or legal advice;
read the provider's current terms (or ask counsel) before showing data to customers.

Sources were read on 2026-12-05. Items marked _unverified_ were not confirmed
on the provider's own pages for this document.

<a id="finnhub-today"></a>

## What MarketHelm uses today

Prices and company data come from Finnhub through
`markethelm/services/api_client.py` (index constituents come from the
`pytickersymbols` package, not Finnhub):

| Endpoint         | Used for                     | Finnhub docs label                                       |
| ---------------- | ---------------------------- | -------------------------------------------------------- |
| `quote`          | Prices, movers, alerts       | No premium label ("Constant polling is not recommended") |
| `stock/profile2` | Company names and metadata   | No premium label                                         |
| `stock/candle`   | RSI close history (optional) | **"Premium Access Required"**                            |

Labels are from the [Finnhub API documentation](https://finnhub.io/docs/api/stock-candles).
Without candle access, RSI uses the closes MarketHelm saved itself; see
[RSI close history](CONFIGURATION.md#rsi-close-history). The client authenticates
with the `X-Finnhub-Token` header, which Finnhub documents as an alternative to
the `token=` query parameter.

<a id="finnhub-terms"></a>

## What Finnhub's terms say

From the [Terms of Service](https://finnhub.io/terms-of-service):

- "All plan listed on Finnhub website is strictly for personal use unless
  explicitly stated otherwise. Personal plan can't be used by any business even
  internally without a written approval."
- "You hereby agree to not redistribute or share access to data or derived results
  from the data obtained from Finnhub with anyone or any 3rd party without written
  approval from Finnhub."
- Personal plans are not available to securities professionals, to use for a
  business or under a business name, or when the cost is deducted as a business expense.
- "All data must be deleted should your subscription to that data ends."
- There is a 30 calls/second cap on top of each plan's limit.

From the [pricing page](https://finnhub.io/pricing) and
[startups and enterprise pricing](https://finnhub.io/pricing-startups-and-enterprise):

- The free plan is $0/month with 60 API calls/minute, and the listed plans are
  marked "Personal Use. Terms apply".
- The commercial offer is "Commercial use. Redistribution right." with pricing
  through sales ("Contact Sales", sales@finnhub.io). Its price and limits are
  _unverified_.
- Paid personal plan prices and their exact candle entitlements are _unverified_;
  the pages render them client-side.

**What this means for MarketHelm:** a hosted MarketHelm that shows Finnhub prices,
projections, or alerts to other people is redistribution of data and derived results.
On a free or personal plan that needs Finnhub's written approval. Self-hosted use,
where each person runs MarketHelm with their own personal key, is the case the
personal terms describe, provided they qualify as non-professional users.

<a id="options"></a>

## Options

| Option                            | What it takes                                                                                                         | Trade-offs                                                         |
| --------------------------------- | --------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------ |
| **A. Finnhub commercial license** | Contact sales@finnhub.io for redistribution rights, candle access, and a rate limit sized for the hosted symbol count | No code change. Price and terms unknown until quoted.              |
| **B. Another licensed provider**  | Pick a provider whose plan explicitly allows display to end users; add an adapter behind `api_client.py`              | Engineering work and new tests. Candidates below are _unverified_. |
| **C. Self-hosted only for now**   | Keep each user on their own key; ship the hosted product later                                                        | No license cost. No hosted customers until A or B.                 |

Candidate providers to evaluate for option B, all _unverified_ for redistribution
terms, real-time versus delayed data, and price: Polygon.io, Alpaca Market Data,
Twelve Data, Tiingo, and Alpha Vantage. Check each one's display or
redistribution clause, exchange fees for real-time US data, WebSocket support for
live prices, and historical daily bars for RSI.

<a id="recommendation"></a>

## Recommendation

Ask Finnhub for a commercial quote first (option A). It needs no code change,
and the request should cover redistribution to logged-in users, `stock/candle`
access, a WebSocket or quote rate for the tracked universe, and whether data is
real-time or delayed. In parallel, price one alternative from option B so there is
a comparison. Until a license allows display to customers, stay with option C:
keep MarketHelm self-hosted on personal keys and do not open a hosted instance
to anyone outside the team.

**Decision: pending owner.** Record the choice, the plan, and the date here when made.
