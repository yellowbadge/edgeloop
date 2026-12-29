import { useState } from "react";
import { get, type PaperRun, type Status } from "./api";
import { Badge, Loading, useLoad, useTheme, type Act, type Theme } from "./common";
import { ApprovalCentre } from "./views/ApprovalCentre";
import { CommandCentre } from "./views/CommandCentre";
import { MarketScout } from "./views/MarketScout";
import { Onboarding } from "./views/Onboarding";
import { PortfolioRisk } from "./views/PortfolioRisk";
import { ResearchLab } from "./views/ResearchLab";
import { Settings } from "./views/Settings";
import { TradeJournal } from "./views/TradeJournal";

const TABS = [
  "Command Centre",
  "Market Scout",
  "Portfolio & Risk",
  "Trade Journal",
  "Research Lab",
  "Approval Centre",
  "Settings",
] as const;

const THEME_CYCLE: Record<Theme, { next: Theme; icon: string; title: string }> = {
  system: { next: "light", icon: "◐", title: "Theme: matching system. Click for light." },
  light: { next: "dark", icon: "☼", title: "Theme: light. Click for dark." },
  dark: { next: "system", icon: "☾", title: "Theme: dark. Click to match system." },
};

function ThemeToggle() {
  const [theme, setTheme] = useTheme();
  const cycle = THEME_CYCLE[theme];
  return (
    <span className="theme-toggle">
      <button type="button" title={cycle.title} aria-label={cycle.title} onClick={() => setTheme(cycle.next)}>
        {cycle.icon} {theme}
      </button>
    </span>
  );
}

export function App() {
  const [tab, setTab] = useState<(typeof TABS)[number]>("Command Centre");
  const [chosen, setChosen] = useState("");
  const [version, setVersion] = useState(0);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState("");
  const state = useLoad(
    async () => ({ status: await get<Status>("/paper/status"), runs: await get<PaperRun[]>("/paper/runs") }),
    `shell:${version}`,
  );

  // Every change goes to the backend, which decides; then everything is read again.
  const act: Act = async (action) => {
    setBusy(true);
    setFailure("");
    try {
      await action();
    } catch (error) {
      setFailure((error as Error).message);
    } finally {
      setVersion((v) => v + 1);
      setBusy(false);
    }
  };

  const loaded = state.data;
  const activeRun = loaded ? (loaded.runs.find((r) => r.id === chosen) ?? loaded.runs[0] ?? null) : null;

  return (
    <div className="shell">
      <Onboarding />
      <aside className="sidebar">
        <div className="brand">
          <span className="mark" aria-hidden="true" />
          <h1>EdgeLoop</h1>
        </div>
        <nav aria-label="Views">
          {TABS.map((name) => (
            <button key={name} aria-current={tab === name ? "page" : undefined} onClick={() => setTab(name)}>
              {name}
            </button>
          ))}
        </nav>
      </aside>
      <div className="main-col">
        <header className="topbar">
          <p className="mode">SIMULATION ONLY · no broker · no live orders</p>
          {loaded && (
            <>
              <p className="context">
                {activeRun ? (
                  <>
                    <Badge tone="positive">PAPER · {activeRun.data_kind}</Badge> Risk:{" "}
                    <strong>{loaded.status.risk_state}</strong> · Last data:{" "}
                    {activeRun.last_session ?? "none processed"}
                  </>
                ) : (
                  <Badge tone="warning">NO PAPER RUN</Badge>
                )}
              </p>
              {loaded.runs.length > 1 && (
                <label>
                  Paper run{" "}
                  <select value={activeRun?.id} onChange={(e) => setChosen(e.target.value)}>
                    {loaded.runs.map((r) => (
                      <option key={r.id} value={r.id}>
                        {r.id.slice(0, 8)} · {r.steps} sessions
                      </option>
                    ))}
                  </select>
                </label>
              )}
            </>
          )}
          <ThemeToggle />
        </header>
        <main className="content">
          {failure && <p role="alert">Action failed: {failure}</p>}
          <Loading state={state}>
            {({ status }) => (
              <>
                {tab === "Command Centre" && <CommandCentre run={activeRun} {...{ status, act, busy, version }} />}
                {tab !== "Command Centre" &&
                  tab !== "Research Lab" &&
                  tab !== "Approval Centre" &&
                  tab !== "Settings" &&
                  !activeRun && <p>Open a paper run from the Command Centre first.</p>}
                {activeRun && tab === "Market Scout" && <MarketScout runId={activeRun.id} version={version} />}
                {activeRun && tab === "Portfolio & Risk" && (
                  <PortfolioRisk runId={activeRun.id} {...{ status, act, busy, version }} />
                )}
                {activeRun && tab === "Trade Journal" && <TradeJournal runId={activeRun.id} version={version} />}
                {tab === "Research Lab" && <ResearchLab version={version} />}
                {tab === "Approval Centre" && <ApprovalCentre version={version} />}
                {tab === "Settings" && <Settings version={version} />}
              </>
            )}
          </Loading>
        </main>
      </div>
    </div>
  );
}
