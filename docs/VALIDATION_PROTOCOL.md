# Validation Protocol

Status: Draft. Numeric promotion thresholds live in [`configs/experiments/evaluation_gates.yaml`](../configs/experiments/evaluation_gates.yaml) and are **not yet set**. Until they are, no experiment can leave DRAFT.

## 1. Champion–challenger
Same snapshot, initial portfolio, calendar, execution model, costs, risk policy, comparators and seed. Only the declared change differs. The validator reruns both arms itself and never trusts metrics reported by the proposer.

## 2. Registration (freezes before any result)
Dataset manifest hashes and rights; feature and label code hash; partitions; purge and embargo; parameter bounds; trial budget; metrics; gate file hash; risk-policy hash; minimum evidence; seed. The protocol hash covers all of these. Any change creates a new experiment.

## 3. Partitions
| Partition | Use | Who may read |
|---|---|---|
| Development | Fit, tune, walk-forward | Researcher, validator |
| Sealed test | One evaluation per registered candidate | Validator only |
| Forward shadow | Data that did not exist at registration | Validator, after maturity |

The **holdout registry** records every access. Once a sealed window has informed a decision it is `CONSUMED`; later generations may use it for development but need new matured data as test.

## 4. Gates, evaluated in order
1. **Integrity (any failure → REJECTED):** leakage checks; rerun reproduces; zero risk violations; no fill without a permitted price; data rights allow validation.
2. **Evidence sufficiency (failure → INCONCLUSIVE):** minimum out-of-sample length, matured decisions, rebalances and regime coverage.
3. **Guardrails (failure → REJECTED):** drawdown, turnover, concentration, stressed-cost result.
4. **Material improvement (not established → INCONCLUSIVE):** paired block-bootstrap lower bound of the net excess return over the champion, after multiple-testing adjustment, against the declared materiality margin.

Higher CAGR or Sharpe alone promotes nothing.

## 5. Multiple testing
Trials per generation are capped (proposed 20, shared across candidates). Failed and abandoned trials count. Confidence levels are adjusted with Holm across the candidates tested on one sealed window. Deflated Sharpe and probability of backtest overfitting (Bailey et al.) are reported as diagnostics, not pass conditions. Holm does not fully cover the informal search a human does while looking at results; forward data is the real defence.

## 6. Shadow stage
Candidate frozen. Each decision is committed with a wall-clock timestamp **before** the execution session's data exist; a missed cutoff is `SKIPPED`, never backfilled. Proposed minimum: 13 weekly reviews and 30 matured decisions. This checks integrity, operation and consistency with the backtest. It is far too short to prove an edge (see [EXPERIMENT_DESIGN.md](EXPERIMENT_DESIGN.md) §3).

## 7. Review and approval
The packet shows the scorecard, fold and regime results, confidence intervals, costs, every trial including failures, trade-offs, data references and artifact hashes. Approval binds to candidate + report + risk policy + run. Any change voids it. No auto-promotion. The Researcher receives only the verdict and failed gate names, never sealed-test metrics.

## 8. Rollback
Restores the last approved strategy configuration at the next weekly boundary. Holdings and ledger are preserved; past trades are never rewritten.

## 9. Isolation, honestly
The validator runs as a separate process with read-only mounts of approved data and its own output directory. On a single-user machine this stops the application's own services and any model from reading sealed data through normal paths. It cannot stop the owner opening the files. The access log and forward shadow address that, not encryption.
