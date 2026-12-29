# EdgeCore reuse matrix and licence review (2026-12-23)

EdgeCore commit `1d42206`, unmodified. In a throwaway clone with `uv sync --frozen`, its suite gave **167 passed** and BUG-001…004 still reproduced with real `polars`.

**Licensing:** `pyproject.toml` declares Apache-2.0, but no LICENSE file is tracked and ownership is unconfirmed (D-01). **No EdgeCore source was copied**; every component below was written fresh from the specification. "Reuse" means the design idea.

| EdgeCore component | Verdict | In EdgeLoop | Reason |
|---|---|---|---|
| `simulate/ledger.py` | Reuse design | `portfolio/ledger.py` | Append-only integer paise with projected positions is sound |
| `simulate/engine.py` | Reject | `orchestration/replay.py`, `execution/simulator.py`, `portfolio/corporate.py` | Ignores corporate actions (BUG-003); order sizing starves rotations (BUG-004) |
| `simulate/costs.py` | Reject | `execution/costs.py` | Wrong sides and rates, slippage booked as a fee (BUG-002) |
| `reports/bootstrap.py` | Rewrite | `validation/bootstrap.py` | Unseeded in use (BUG-001) |
| `features/builder.py` | Rewrite | `features/build.py`, `data/universe.py` | Depends on a stored adjusted close; EdgeLoop adjusts point-in-time |
| `data/contracts.py`, `time_contract.py` | Reuse design | `domain.py` | Availability timestamps kept; no rights or actions there |
| `data/fixtures.py` | Rewrite | `data/synthetic.py` | New planted edge cases |
| `data/manifest.py`, `snapshot_persistence.py` | Rewrite | `data/snapshot.py` | Manifest must carry rights and content hashes |
| `db/`, `migrations/0001_init.sql` | Rewrite | `db/` | Schema needs rights, lineage and audit; migrations via Alembic |
| `models/momentum.py` | Rewrite | `signals/baseline.py` | Fixed rule from ALGORITHMS §3 |
| `models/lgbm_forecast.py`, `topk_lgbm.py` | Defer (M3) | – | ML is out of scope until the foundation is accepted |
| `policy/` | Defer (M3–M4) | – | Depends on forecasts |
| `paper/` | Reject | – (M2) | Unpriced holdings valued at zero (BUG-005); needs a risk gate |
| `reports/splits.py`, `metrics.py`, `benchmark.py`, `render.py`, `persistence.py` | Defer (M3–M4) | – | Re-examine with tests when validation is built |
| `api/`, `cli/` | Rewrite | `api/`, `cli/` | Thin adapters over one service class |
| `tests/` | Reuse ideas | `tests/` | Ledger and point-in-time property tests informed ours |

## Dependency licences (installed versions)
Runtime (Alembic, FastAPI, Starlette, Uvicorn, Pydantic, SQLAlchemy, Typer, Click, Polars, PyYAML, React) are MIT or BSD. Development only: MPL-2.0 (Hypothesis, pathspec, certifi, lightningcss), Apache-2.0, BSD, MIT, PSF, ISC, BlueOak, CC0. No GPL or AGPL found. This is a scan of package metadata, not legal advice. `npm audit` at install: 0 vulnerabilities; no Python vulnerability scan has been run (M6-05).
