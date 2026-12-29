"""Statistical power of the proposed evaluation gates. Purely simulated: no market or test-set data.

Model: daily paired (challenger - champion) returns are Gaussian AR(1) with annualised stationary
volatility sigma_d. The decision rule mirrors the gate: one-sided circular block bootstrap lower bound
above the margin AND point estimate at or above the floor. Run: uv run python scripts/power_analysis.py
"""

from __future__ import annotations

from statistics import NormalDist

import numpy as np

YEAR, BLOCK, SIMS, RESAMPLES = 252, 5, 1000, 2000
Z = NormalDist().inv_cdf
RNG = np.random.default_rng(20261223)


def mde(sigma: float, years: float, alpha: float = 0.05, power: float = 0.80) -> float:
    """Minimum detectable annual excess (%), i.i.d. normal approximation."""
    return (Z(1 - alpha) + Z(power)) * sigma / years**0.5


def ar1(n: int, sigma: float, phi: float, sims: int) -> np.ndarray:
    scale = sigma / YEAR**0.5
    noise = RNG.standard_normal((sims, n)) * scale * (1 - phi**2) ** 0.5
    out = np.empty((sims, n))
    out[:, 0] = RNG.standard_normal(sims) * scale
    for t in range(1, n):
        out[:, t] = phi * out[:, t - 1] + noise[:, t]
    return out


def bootstrap(series: np.ndarray, alphas: tuple[float, ...]) -> tuple[np.ndarray, np.ndarray]:
    """Annualised point estimate and lower bounds (one column per alpha) for zero-true-mean series."""
    sims, n = series.shape
    wrapped = np.concatenate([series, series[:, : BLOCK - 1]], axis=1)
    cumulative = np.concatenate([np.zeros((sims, 1)), np.cumsum(wrapped, axis=1)], axis=1)
    sums = cumulative[:, BLOCK:] - cumulative[:, :-BLOCK]  # sum of the block starting at each day
    blocks = n // BLOCK
    bounds = np.empty((sims, len(alphas)))
    for i in range(sims):
        means = sums[i][RNG.integers(0, n, size=(RESAMPLES, blocks))].sum(axis=1) / (blocks * BLOCK)
        bounds[i] = np.quantile(means, alphas) * YEAR
    return series.mean(axis=1) * YEAR, bounds


def pass_rates() -> None:
    effects = (0.0, 2.0, 4.0, 6.0, 10.0)
    print("\nP(pass improvement gate), sigma_d=4%, margin 0, point floor 2%")
    print("years phi  test            " + "".join(f"true {e:>4.0f}%  " for e in effects))
    for years in (3, 5):
        for phi in (0.0, 0.2):
            estimate, bounds = bootstrap(ar1(years * YEAR, 4.0, phi, SIMS), (0.05, 0.05 / 20))
            for column, name in enumerate(("single trial", "Holm worst/20")):
                rates = [np.mean((bounds[:, column] + e > 0) & (estimate + e >= 2.0)) for e in effects]
                print(f"{years:>5} {phi:.1f}  {name:<15}" + "".join(f"{r:>9.1%}  " for r in rates))


def margin_cost() -> None:
    print("\nP(pass), 3y, phi 0, single trial, sigma_d=4%: effect of margin and point floor")
    estimate, bounds = bootstrap(ar1(3 * YEAR, 4.0, 0.0, SIMS), (0.05,))
    for margin, floor in ((0.0, 1.0), (0.0, 2.0), (1.0, 3.0), (2.0, 2.0)):
        rates = [np.mean((bounds[:, 0] + e > margin) & (estimate + e >= floor)) for e in (0, 2, 4, 6)]
        print(
            f"margin {margin:.0f} floor {floor:.0f}: "
            + "  ".join(f"{r:6.1%}" for r in rates)
            + "   (true 0/2/4/6%)"
        )


def max_drawdown(returns: np.ndarray) -> np.ndarray:
    wealth = np.cumprod(1 + returns, axis=1)
    peak = np.maximum.accumulate(np.maximum(wealth, 1.0), axis=1)
    return (1 - wealth / peak).max(axis=1) * 100


def drawdown_noise(sims: int = 20_000) -> None:
    print("\nP(challenger rejected on drawdown) when it has NO worse true risk (champion vol 15%, mean 8%)")
    n = 3 * YEAR
    for sigma in (2.0, 4.0, 8.0):
        champion = 0.08 / YEAR + RNG.standard_normal((sims, n)) * 0.15 / YEAR**0.5
        # Same mean and total volatility; correlation set so the difference has volatility sigma_d.
        rho = 1 - (sigma / 100) ** 2 / (2 * 0.15**2)
        shock = (champion - 0.08 / YEAR) * rho
        challenger = (
            0.08 / YEAR + shock + (1 - rho**2) ** 0.5 * 0.15 / YEAR**0.5 * RNG.standard_normal((sims, n))
        )
        gap = max_drawdown(challenger) - max_drawdown(champion)
        print(
            f"sigma_d {sigma:.0f}%: " + "  ".join(f">{t:.0f}pp {np.mean(gap > t):5.1%}" for t in (0, 1, 2, 3))
        )


def main() -> None:
    print("Minimum detectable annual excess (%), one-sided 5%, power 80%, i.i.d.")
    print("sigma_d   13wk    1y    3y    5y")
    for sigma in (2.0, 4.0, 8.0):
        print(f"{sigma:>6.0f}% " + "".join(f"{mde(sigma, t):6.1f}" for t in (0.25, 1, 3, 5)))
    print(
        "\nMDE multiplier from AR(1) dependence: "
        + ", ".join(f"phi={p}: x{((1 + p) / (1 - p)) ** 0.5:.2f}" for p in (0.1, 0.2, 0.4))
    )
    ratio = (Z(1 - 0.05 / 20) + Z(0.8)) / (Z(0.95) + Z(0.8))
    print(f"MDE multiplier, Holm first step with 20 trials: x{ratio:.2f} (needs x{ratio**2:.2f} more data)")
    pass_rates()
    margin_cost()
    drawdown_noise()


if __name__ == "__main__":
    main()
