// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import type { Trial } from "../api";
import { MetricsComparison } from "./ResearchLab";

afterEach(cleanup);

function trial(overrides: Partial<Trial>): Trial {
  return {
    trial_id: "trial0001deadbeef",
    generation_id: "gen-test",
    status: "registered",
    hypothesis: null,
    finding_ids: null,
    champion_config_hash: "champ0001",
    challenger_config_hash: "chal0001",
    window_start: "2026-01-01",
    window_end: "2026-06-01",
    metrics: null,
    failed_gates: null,
    registered_at: "2026-01-01T00:00:00+00:00",
    decided_at: null,
    reviewed_by: null,
    review_note: null,
    ...overrides,
  };
}

it("shows a pending message, not a scorecard, before the generation is evaluated", () => {
  render(<MetricsComparison trial={trial({ status: "running", metrics: null })} />);
  expect(screen.getByText(/registered but not yet evaluated/)).toBeTruthy();
  expect(screen.queryByText("PASSED")).toBeNull();
});

it("flags a terminal trial with no stored metrics as unavailable, never as a pass", () => {
  render(<MetricsComparison trial={trial({ status: "passed", metrics: null })} />);
  expect(screen.getByRole("alert").textContent).toMatch(/no stored metrics/);
  expect(screen.getByRole("alert").textContent).toMatch(/do not infer a verdict/);
});

it("renders a PASSED trial's scorecard with every gate within limit", () => {
  render(
    <MetricsComparison
      trial={trial({
        status: "passed",
        failed_gates: [],
        metrics: {
          oos_years: 1.2,
          matured_decisions: 52,
          drawdown_worsening_pp: 0.3,
          turnover_ratio: 0.6,
          stressed_excess_return_pct: 0.5,
          excess_return_pct: 3.5,
          excess_lower_bound_pct: 0.8,
        },
      })}
    />,
  );
  expect(screen.getByText("PASSED")).toBeTruthy();
  expect(screen.getByText("+3.50%")).toBeTruthy();
  expect(screen.getAllByText(/within limit/).length).toBe(7);
  expect(screen.queryByText(/breached/)).toBeNull();
});

it("renders a REJECTED trial and marks only its breached gate", () => {
  render(
    <MetricsComparison
      trial={trial({
        status: "rejected",
        failed_gates: ["max_drawdown_worsening_pp"],
        metrics: {
          oos_years: 1.2,
          matured_decisions: 52,
          drawdown_worsening_pp: 2.5,
          turnover_ratio: 0.6,
          stressed_excess_return_pct: 0.5,
          excess_return_pct: 3.5,
          excess_lower_bound_pct: 0.8,
        },
      })}
    />,
  );
  expect(screen.getByText("REJECTED")).toBeTruthy();
  expect(screen.getByText(/breached \(observed: 2.50\)/)).toBeTruthy();
  expect(screen.getAllByText(/within limit/).length).toBe(6);
});

it("renders an INCONCLUSIVE trial without implying either a pass or a fail", () => {
  render(
    <MetricsComparison
      trial={trial({
        status: "inconclusive",
        failed_gates: ["min_oos_years", "min_matured_decisions"],
        metrics: {
          oos_years: 0.3,
          matured_decisions: 10,
          drawdown_worsening_pp: 0.1,
          turnover_ratio: 0.4,
          stressed_excess_return_pct: 0.2,
          excess_return_pct: 2.5,
          excess_lower_bound_pct: 0.1,
        },
      })}
    />,
  );
  expect(screen.getByText("INCONCLUSIVE")).toBeTruthy();
  expect(screen.getByText(/Insufficient evidence/)).toBeTruthy();
});

it("shows a null turnover ratio as champion-never-traded, never as the literal NaN", () => {
  render(
    <MetricsComparison
      trial={trial({
        status: "passed",
        failed_gates: [],
        metrics: {
          oos_years: 1.2,
          matured_decisions: 52,
          drawdown_worsening_pp: 0.1,
          turnover_ratio: null,
          stressed_excess_return_pct: 0.5,
          excess_return_pct: 3.5,
          excess_lower_bound_pct: 0.8,
        },
      })}
    />,
  );
  // appears both in the scorecard row and in the max_turnover_ratio gate's observed value
  expect(screen.getAllByText(/champion made no trades in this window/).length).toBeGreaterThan(0);
  expect(screen.queryByText(/NaN/)).toBeNull();
});

it("degrades safely on a malformed metrics blob instead of throwing or crashing a format call", () => {
  render(
    <MetricsComparison
      trial={trial({
        status: "passed",
        failed_gates: [],
        metrics: {
          excess_return_pct: "not-a-number",
          champion_base: null,
          challenger_base: 42,
          // oos_years, matured_decisions, drawdown_worsening_pp, turnover_ratio, etc. absent entirely
        },
      })}
    />,
  );
  expect(screen.getByText("PASSED")).toBeTruthy();
  // every unusable/missing figure renders as the placeholder, never as a thrown error or "NaN"/"undefined"
  expect(screen.queryByText(/NaN/)).toBeNull();
  expect(screen.queryByText(/undefined/)).toBeNull();
});
