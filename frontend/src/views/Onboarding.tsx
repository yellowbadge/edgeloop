import { useState, type ReactNode } from "react";
import { Badge, Panel } from "../common";

const DISMISSED_KEY = "edgeloop-onboarding-dismissed";

// Mirrors common.tsx's readStoredTheme: storage can be unavailable (private browsing, this
// project's own jsdom test environment), so a failed read/write just means the wizard shows
// again next reload rather than crashing the whole shell.
function readDismissed(): boolean {
  try {
    return localStorage.getItem(DISMISSED_KEY) === "1";
  } catch {
    return false;
  }
}

function writeDismissed(): void {
  try {
    localStorage.setItem(DISMISSED_KEY, "1");
  } catch {
    // see readDismissed above
  }
}

type Step = { title: string; body: ReactNode };

const STEPS: Step[] = [
  {
    title: "What EdgeLoop is",
    body: (
      <p>
        EdgeLoop is a local-first research and paper-trading terminal.{" "}
        <Badge tone="warning">SIMULATION ONLY</Badge> There is no broker connection and no order-capable
        credential anywhere in this build -- nothing here can place a real trade.
      </p>
    ),
  },
  {
    title: "Get synthetic data",
    body: (
      <p>
        Everything in this preview starts from the CLI, never this UI. From a terminal:{" "}
        <code>uv run edgeloop paper demo</code> seeds a synthetic dataset and a ready-made paper run in one
        step, then reload this page.
      </p>
    ),
  },
  {
    title: "Find your way around",
    body: (
      <p>
        <strong>Command Centre</strong> is the paper run's status and NAV. <strong>Market Scout</strong>,{" "}
        <strong>Portfolio &amp; Risk</strong> and <strong>Trade Journal</strong> drill into one run.{" "}
        <strong>Research Lab</strong> shows the Scout/Critic/Researcher agents' own synthetic findings and
        trials. <strong>Approval Centre</strong> is read-only evidence for a human promotion decision --
        nothing there approves, rolls back or activates anything by itself.
      </p>
    ),
  },
];

export function Onboarding() {
  const [dismissed, setDismissed] = useState(readDismissed);
  const [step, setStep] = useState(0);
  if (dismissed) return null;
  const last = step === STEPS.length - 1;
  const finish = () => {
    writeDismissed();
    setDismissed(true);
  };
  return (
    <div className="onboarding-overlay" role="dialog" aria-modal="true" aria-labelledby="onboarding-title">
      <Panel labelledBy="onboarding-title">
        <h2 id="onboarding-title">
          Welcome to EdgeLoop ({step + 1}/{STEPS.length}) -- {STEPS[step].title}
        </h2>
        {STEPS[step].body}
        <p>
          {step > 0 && (
            <button type="button" onClick={() => setStep((s) => s - 1)}>
              Back
            </button>
          )}{" "}
          {last ? (
            <button type="button" onClick={finish}>
              Got it, start exploring
            </button>
          ) : (
            <button type="button" onClick={() => setStep((s) => s + 1)}>
              Next
            </button>
          )}{" "}
          <button type="button" onClick={finish} className="onboarding-skip">
            Skip
          </button>
        </p>
      </Panel>
    </div>
  );
}
