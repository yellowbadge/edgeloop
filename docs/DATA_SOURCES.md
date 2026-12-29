# Data Sources and Integration Plan

Checked: **2026-12-23** from the public pages linked below, through a fetch service that may return a recent cached copy. **No account, token, API call or data download was made.** Re-verify before implementing.

## Matrix
| Source | State in v1 | Research | ML / backtest | Paper | Public fixture | Live |
|---|---|---|---|---|---|---|
| Synthetic | Default, built in M1 | Yes | Mechanics | Mechanics | Yes | No |
| Authorised CSV/Parquet | M1 | Per licence | Per licence | Per licence | Only if redistributable | No |
| Upstox Analytics | Off; spike after approval | Private | Private | Private | No | No |
| NSE MCP | **Removed from v1** (D-06) | – | No | No | No | No |
| Licensed provider | Interface only | Per agreement | Per agreement | Per agreement | Per agreement | No |

## Upstox
- [Analytics token](https://upstox.com/developer/api-documentation/analytics-token/): 1-year, read-only, GET only, cannot trade; market data needs no static IP; one token per account.
- [Usage policy](https://upstox.com/developer/api-documentation/api-usage-policy/): own-analysis fetch, long-term private storage, backtesting, ML research and private paper trading allowed; showing data to other users or redistribution not allowed, free or paid.
- [Historical candles V3](https://upstox.com/developer/api-documentation/v3/get-historical-candle-data/):
  `GET https://api.upstox.com/v3/historical-candle/{instrument_key}/days/1/{to_date}/{from_date}` with `Authorization: Bearer <token>`; key like `NSE_EQ|INE848E01016` (URL-encoded). Daily data documented from January 2000, at most one decade per request.
- [Rate limits](https://upstox.com/developer/api-documentation/rate-limiting/): 50/s, 500/min, 2,000 per 30 min for historical candles; 429 `UDAPI10005`; repeated breaches can suspend access. The adapter will self-limit to 5/s.
- Cost: the token is documented as part of the API; account opening or maintenance charges were **not** checked.
- Allow-list: historical candles, and instrument master and market-calendar endpoints **once their exact paths are verified**. No order, holding, funds, margin or account endpoint.

## NSE MCP: removed from v1
Decision D-06 (2026-12-23). No adapter will be built. Access grants no right to train AI systems or models, and NSE's website terms restrict storage, automated collection and simulation, so it cannot lawfully feed this system's research. Official sources: [NSE MCP page](https://www.nseindia.in/nse-mcp) and [terms of use](https://www.nseindia.in/static/nse-terms-of-use). The importer also refuses manifests naming nseindia as a source. Revisit only with written permission.

## Unverified items the spike must answer
| # | Question | If unfavourable |
|---|---|---|
| Q1 | Are daily bars raw or split/bonus adjusted? Dividends? | Block until corporate-action source exists; never double-adjust |
| Q2 | Are delisted and suspended securities retrievable? | Label "restricted universe" |
| Q3 | Point-in-time index or universe membership? (Not offered as far as we found) | Authorised membership file, else exploratory only |
| Q4 | Corporate actions with announcement dates? | Separate authorised source required |
| Q5 | Sector classification with dates? | Single "unknown" bucket (restrictive) |
| Q6 | Timestamps, session boundaries, partial current-day candle | Accept completed sessions only |
| Q7 | Observed latency, errors, token-expiry behaviour | Adjust retry policy |
| Q8 | Benchmark total-return series and its terms | Comparator shown unavailable |

## Spike test plan (DATA-04, needs written approval)
Founder creates the token and stores it in Keychain. Scope: 5 equities plus one index, two years, under 50 requests. Record contract, symbol/ISIN matching, gaps, adjustment behaviour around one known split, errors and rate behaviour. Output is a findings note with **no price values**. The developer's AI assistant runs code but must not print or read raw provider rows.

## Zero-cost offline fallback
Seeded synthetic generator plus user-supplied permitted files. Every component and test works with networking disabled. An unavailable provider is marked unavailable and blocks dependent decisions; there is no silent switch.

## Missing data needed for unbiased real research
Historical constituents, delisting outcomes, corporate actions with availability times, dated sector mapping, exchange calendar, a licensed total-return benchmark.
