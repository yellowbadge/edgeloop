# Proposed paper-risk policy `paper-v1` (awaiting approval)

Status: **not approved, not usable.** `configs/risk/paper-v1.proposed.yaml` has no `approved_by`, so the
loader refuses it. These are conservative judgement calls for simulation, not advice, and no market data
or result was used to choose them.

**This is about real-data use only.** The founder separately approved a revised policy for
**synthetic simulation** (D-09, 2026-12-23): `configs/risk/synthetic-test-v2.yaml`, documented in
[RISK_POLICY](RISK_POLICY.md). That resolution does not touch this file or this question — real-data
paper trading is still blocked on charge verification (EL-005/EL-006) and a data source decision
(D-04/D-05) regardless of what happens here.

The note below about the baseline's 10% target binding on every entry is now resolved differently for
the synthetic case: `synthetic-test-v2.yaml` keeps the 10% cap and adds a separate 8% target instead of
lowering the cap to 8%. Whether that same split (rather than an 8% cap) should also apply here, to the
real-data proposal, is still open.

| Limit | Proposed | Test value | Why | Cost of being this strict | Looser alternative |
|---|---|---|---|---|---|
| `max_position_pct` | 8 | 10 | A 25% gap in one name costs 2% of NAV, the daily review trigger | The 10-name baseline is clipped to about 80% invested | 10 |
| `max_sector_pct` | 25 | 25 | No single theme above a quarter | Rejects momentum clusters, which are common | 30 |
| `max_gross_pct` | 90 | 95 | Long only with a margin for charges and gaps | Some cash drag | 95 |
| `min_cash_pct` | 10 | 5 | Matches gross; absorbs charges and failed sells | Cash drag | 5 |
| `max_adv_pct` | 1 | 2 | Keeps assumed price impact small | Excludes thin names | 2 |
| `max_participation_pct` | 5 | 10 | Conservative fill assumption | More partial fills | 10 |
| `max_open_gap_pct` | 5 | 8 | Do not chase a gap the signal never saw | Misses strong continuations | 8 |
| `max_daily_loss_pct` | 2 | 2 | Forces a look after a bad day | Frequent reviews in volatile weeks | 3 |
| `max_drawdown_pct` | 10 | 10 | Hard stop needing a human reset | Can stop just before recovery | 15 |
| `cost_buffer_pct`, `order_valid_sessions`, `review_on_halted_holding` | 1, 3, true | same | Operational | – | – |

Note that the baseline targets 10% per name, so an 8% position cap binds on every entry. That is
deliberate (the gate, not the strategy, sets the ceiling), but you may prefer 10.

## To approve
Edit the values you want, set `approved_by` to your name and date, and rename the file to
`paper-v1.yaml`. It still cannot be used on real data until charge accuracy is verified and a data source
is approved.
