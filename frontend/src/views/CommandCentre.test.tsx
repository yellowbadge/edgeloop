import { expect, it } from "vitest";
import type { Finding, PromotionEvent, RiskEvent } from "../api";
import { buildActivity, navPath } from "./CommandCentre";

type NavPoint = { session: string; nav_paise: number; drawdown: number };

function point(session: string, nav_paise: number): NavPoint {
  return { session, nav_paise, drawdown: 0 };
}

it("plots a rising series with the highest NAV at the smallest y", () => {
  const points = [point("2026-01-01", 100), point("2026-01-02", 200), point("2026-01-03", 300)];
  const d = navPath(points, 100, 50, 10);
  expect(d).toMatch(/^M 10 40 L 50 25 L 90 10$/);
});

it("plots a falling series with the lowest NAV at the largest y", () => {
  const points = [point("2026-01-01", 300), point("2026-01-02", 200), point("2026-01-03", 100)];
  const d = navPath(points, 100, 50, 10);
  expect(d).toMatch(/^M 10 10 L 50 25 L 90 40$/);
});

it("centres a flat series vertically without dividing by zero", () => {
  const points = [point("2026-01-01", 500), point("2026-01-02", 500), point("2026-01-03", 500)];
  const d = navPath(points, 100, 50, 10);
  expect(d).toBe("M 10 25 L 50 25 L 90 25");
});

it("returns an empty path for fewer than two points", () => {
  expect(navPath([], 100, 50, 10)).toBe("");
  expect(navPath([point("2026-01-01", 100)], 100, 50, 10)).toBe("");
});

it("returns an empty path for non-finite NAV data", () => {
  const points = [point("2026-01-01", 100), point("2026-01-02", NaN)];
  expect(navPath(points, 100, 50, 10)).toBe("");
});

it("returns an empty path for invalid dimensions", () => {
  const points = [point("2026-01-01", 100), point("2026-01-02", 200)];
  expect(navPath(points, 0, 50, 10)).toBe("");
  expect(navPath(points, 100, 50, 60)).toBe(""); // pad consumes the whole plot area
});

function riskEvent(at: string, code: string): RiskEvent {
  return { seq: 1, session: "2026-01-01", from_state: "RUNNING", to_state: "PAUSED", code, actor: "system", reason: "r", at };
}

function finding(at: string, category: string): Finding {
  return {
    id: "f1",
    paper_run_id: "r1",
    as_of: "2026-01-01",
    category,
    decision_ids: [],
    sample_count: 1,
    observation: "obs",
    pattern: null,
    uncertainty: "low",
    created_at: at,
  };
}

function promotion(at: string, event: "approved" | "rolled_back"): PromotionEvent {
  return {
    promotion_id: "p1",
    event,
    shadow_run_id: "s1",
    trial_id: "t1",
    prior_champion_config_hash: null,
    new_champion_config_hash: null,
    policy_hash: null,
    gates_hash: null,
    dataset_snapshot_id: null,
    validation_manifest_hash: null,
    reviewed_by: "founder",
    note: null,
    at,
  };
}

it("merges risk, Critic and promotion activity into one feed, newest first", () => {
  const items = buildActivity(
    [riskEvent("2026-01-01T10:00:00Z", "HALT")],
    [finding("2026-01-01T12:00:00Z", "slippage")],
    [promotion("2026-01-01T08:00:00Z", "approved")],
  );
  expect(items.map((i) => i.source)).toEqual(["Critic", "Risk", "Validator"]);
});

it("caps the feed at 15 items even with more activity than that", () => {
  const manyFindings = Array.from({ length: 20 }, (_, i) => finding(`2026-01-01T00:${i.toString().padStart(2, "0")}:00Z`, "x"));
  expect(buildActivity([], manyFindings, [])).toHaveLength(15);
});

it("is empty when there is no activity of any kind", () => {
  expect(buildActivity([], [], [])).toEqual([]);
});
