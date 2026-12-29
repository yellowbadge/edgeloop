# Data coverage and cost (DATA-06)

Checked **2026-12-23** from public pages only, through a fetch service that may serve a recent cached copy.
No account, token, data request or download was made. "Unverified" means we found no official statement.

| | Upstox (historical candles V3) | NSE Data & Analytics, End of Day | Synthetic (built in) |
|---|---|---|---|
| Coverage | Daily, weekly and monthly from January 2000; daily requests limited to one decade each. Minute and hour data from January 2022 | End-of-day bhavcopy and security/trade details for CM, F&O and debt segments. History depth per subscription: **unverified** | As configured |
| Price adjustment (splits, bonus, dividends) | **Unverified**: the candle page says nothing either way | **Unverified** | Raw, with explicit corporate actions |
| Delisted and suspended securities | **Unverified** | **Unverified** | Planted delisting |
| Point-in-time universe / index membership | **Unverified** (none found) | **Unverified** | Yes |
| Corporate actions with announcement time | **Unverified** | Separate paid corporate-data product; contents **unverified** | Yes |
| Published cost | API and Analytics Token stated as free. Account charges not checked | Capital Market End of Day: ₹1,00,000 domestic, USD 5,500 international, per display medium (the tariff note is written for data vendors; the period and private-research price are **unverified**) | ₹0 |
| Rate limits | 50/s, 500/min, 2,000 per 30 min | Not applicable (file delivery) | None |
| Licence for private research and simulation | Usage policy permits private storage, backtesting, ML research and private paper trading; no redistribution | Subject to NSE agreement and data policy: **not reviewed in detail** | Unrestricted |

Sources: [Upstox historical candles](https://upstox.com/developer/api-documentation/v3/get-historical-candle-data/),
[Upstox Analytics Token](https://upstox.com/developer/api-documentation/analytics-token/),
[Upstox usage policy](https://upstox.com/developer/api-documentation/api-usage-policy/),
[NSE paid historical data](https://www.nseindia.in/static/market-data/eod-historical-data-subscription),
[NSE End of Day tariff](https://nsearchives.nseindia.com/web/mediaattachment/2026-04/Download_End_of_the_Day_Data_Tariff_20260424120810.pdf),
[NSE data policy](https://www.nseindia.in/static/market-data/nse-data-policy).

## Consequence
No real source is approved for use. Before any unbiased real-data research we need verified adjustment
behaviour, delisted coverage, point-in-time membership and announcement-time corporate actions. An
Upstox spike (see DATA_SOURCES) could answer the first two. It needs separate written approval.
