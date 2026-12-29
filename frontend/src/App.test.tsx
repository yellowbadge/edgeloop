// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { App } from "./App";
import { takeToken } from "./api";
import { rupees } from "./common";

// This project's jsdom test environment has no real origin, so the real `localStorage` throws
// (see common.tsx's readStoredTheme) -- a tiny in-memory stand-in lets onboarding-dismissal and
// safe-export tests below exercise real persistence rather than only its try/catch fallback.
function fakeStorage() {
  const store = new Map<string, string>();
  return {
    getItem: (k: string) => store.get(k) ?? null,
    setItem: (k: string, v: string) => void store.set(k, v),
    removeItem: (k: string) => void store.delete(k),
    clear: () => store.clear(),
  };
}

beforeEach(() => vi.stubGlobal("localStorage", fakeStorage()));
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  sessionStorage.clear();
});

const run = {
  id: "abc123",
  data_kind: "SYNTHETIC",
  strategy_id: "momentum-trend-v1",
  policy_id: "synthetic-test-v1",
  last_session: "2026-01-02",
  dataset_as_of: "2026-09-11",
  steps: 5,
  total_steps: 248,
  nav_paise: 100_000_000,
  cash_paise: 100_000_000,
  drawdown: 0,
  latest_job: null,
};

function backend(state = "HALTED") {
  const calls: { url: string; method: string; headers: Record<string, string>; body?: string }[] = [];
  vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
    calls.push({
      url,
      method: init?.method ?? "GET",
      headers: init?.headers as Record<string, string>,
      body: init?.body as string,
    });
    if (url.endsWith("/paper/status")) return Response.json({ risk_state: state, risk_events: [] });
    if (url.endsWith("/paper/runs")) return Response.json([run]);
    if (url.endsWith("/portfolio")) {
      return Response.json({
        as_of: "2026-01-02",
        positions: [],
        sectors: {},
        open_orders: [],
        limits: {},
        nav_paise: 0,
        stale: false,
      });
    }
    if (url.includes("/risk/")) return Response.json({ message: "cannot reset while RUNNING" }, { status: 409 });
    return Response.json([]);
  });
  return calls;
}

it("formats integer paise in Indian grouping", () => {
  expect(rupees(100_000_000)).toBe("₹10,00,000.00");
});

it("takes the token from the fragment and removes it from the address", () => {
  window.location.hash = "#token=secret-test-token";
  expect(takeToken()).toBe("secret-test-token");
  expect(window.location.hash).toBe("");
  expect(takeToken()).toBe("secret-test-token");
});

it("labels the run as synthetic paper and shows the last data date", async () => {
  backend();
  render(<App />);
  expect(await screen.findByText("PAPER · SYNTHETIC")).toBeTruthy();
  expect(screen.getByText(/Last data: 2026-01-02/)).toBeTruthy();
  // shown both in the persistent topbar and again in the Command Centre panel below it
  expect(screen.getAllByText("HALTED").length).toBe(2);
});

it("offers only reset while halted, needs a reason and shows the backend's refusal", async () => {
  const calls = backend();
  window.location.hash = "#token=secret-test-token";
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: "Portfolio & Risk" }));
  const reset = (await screen.findByRole("button", { name: "Reset" })) as HTMLButtonElement;
  expect(screen.queryByRole("button", { name: "Resume" })).toBeNull();
  expect(reset.disabled).toBe(true);
  fireEvent.change(screen.getByLabelText(/Reason/), { target: { value: "reviewed" } });
  fireEvent.click(reset);
  await waitFor(() => expect(screen.getByRole("alert").textContent).toContain("cannot reset"));
  const sent = calls.find((c) => c.method === "POST")!;
  expect(sent.url).toBe("/api/v1/paper/risk/reset");
  expect(sent.headers["x-edgeloop-token"]).toBe("secret-test-token");
  expect(JSON.parse(sent.body!)).toEqual({ reason: "reviewed" });
});

it("shows the API error instead of an empty terminal", async () => {
  vi.stubGlobal("fetch", async () => Response.json({ message: "store unavailable" }, { status: 409 }));
  render(<App />);
  expect((await screen.findByRole("alert")).textContent).toContain("store unavailable");
});

it("UI-07: a first visit shows the onboarding wizard over the shell, and Skip dismisses it for good", async () => {
  backend();
  render(<App />);
  await screen.findByText("PAPER · SYNTHETIC");
  expect(screen.getByRole("dialog")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Skip" }));
  expect(screen.queryByRole("dialog")).toBeNull();
  cleanup();
  render(<App />); // simulates a reload: a fresh App instance, same localStorage
  await screen.findByText("PAPER · SYNTHETIC");
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("UI-09: no tab anywhere offers a file upload, export or download control", async () => {
  localStorage.setItem("edgeloop-onboarding-dismissed", "1"); // this is a safe-export check, not onboarding's
  backend();
  render(<App />);
  await screen.findByText("PAPER · SYNTHETIC");
  for (const name of [
    "Command Centre",
    "Market Scout",
    "Portfolio & Risk",
    "Trade Journal",
    "Research Lab",
    "Approval Centre",
    "Settings",
  ] as const) {
    fireEvent.click(screen.getByRole("button", { name }));
    expect(document.querySelector('input[type="file"]')).toBeNull();
    expect(screen.queryByRole("button", { name: /export|download|upload/i })).toBeNull();
  }
});
