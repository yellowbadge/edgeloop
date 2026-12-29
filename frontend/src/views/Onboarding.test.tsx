// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { Onboarding } from "./Onboarding";

// This project's jsdom test environment has no real origin, so the real `localStorage` throws
// (see common.tsx's readStoredTheme) -- a tiny in-memory stand-in lets the dismissal-persistence
// behaviour itself be tested rather than only its try/catch fallback.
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
});

it("shows the first step on a fresh browser and steps forward with Next", () => {
  render(<Onboarding />);
  expect(screen.getByText(/What EdgeLoop is/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Next" }));
  expect(screen.getByText(/Get synthetic data/)).toBeTruthy();
});

it("Skip dismisses immediately from any step and persists the dismissal", () => {
  render(<Onboarding />);
  fireEvent.click(screen.getByRole("button", { name: "Skip" }));
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(localStorage.getItem("edgeloop-onboarding-dismissed")).toBe("1");
});

it("does not render again once already dismissed", () => {
  localStorage.setItem("edgeloop-onboarding-dismissed", "1");
  render(<Onboarding />);
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("reaching the last step offers to finish instead of Next, and finishing dismisses it", () => {
  render(<Onboarding />);
  fireEvent.click(screen.getByRole("button", { name: "Next" }));
  fireEvent.click(screen.getByRole("button", { name: "Next" }));
  expect(screen.queryByRole("button", { name: "Next" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Got it, start exploring" }));
  expect(screen.queryByRole("dialog")).toBeNull();
});
