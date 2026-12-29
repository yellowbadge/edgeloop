import {
  get,
  post,
  type Dataset,
  type Finding,
  type PaperRun,
  type Portfolio,
  type PromotionEvent,
  type ResearchRun,
  type Status,
} from "../api";
import { Badge, Loading, Panel, Stat, StatGrid, Table, percent, rupees, useLoad, type Act, type Tone } from "../common";

type Props = { run: PaperRun | null; status: Status; act: Act; busy: boolean; version: number };

type NavPoint = Portfolio["history"][number];

/** Turns an ascending NAV series into an SVG line-chart path, scaled to fit (width x height) with
 * `pad` kept clear on every side so the line never touches the frame. Multiple reasonable designs
 * exist here (a straight-line path vs. a smoothed curve, how to handle a single-point or flat
 * series, whether to pad proportionally or by a fixed amount) -- this is exactly the kind of
 * judgement call worth making by hand rather than guessing at. */
export function navPath(points: NavPoint[], width: number, height: number, pad: number): string {
  if (points.length < 2 || !Number.isFinite(width) || !Number.isFinite(height) || !Number.isFinite(pad)) {
    return "";
  }
  const navs = points.map((p) => p.nav_paise);
  if (navs.some((n) => !Number.isFinite(n))) return "";
  const maxNav = Math.max(...navs);
  const minNav = Math.min(...navs);
  const plotWidth = width - 2 * pad;
  const plotHeight = height - 2 * pad;
  if (plotWidth <= 0 || plotHeight <= 0) return "";

  const x = (i: number) => pad + (points.length === 1 ? 0 : (i / (points.length - 1)) * plotWidth);
  const y = (nav: number) =>
    maxNav === minNav ? pad + plotHeight / 2 : pad + ((maxNav - nav) / (maxNav - minNav)) * plotHeight;

  return points.map((p, i) => `${i === 0 ? "M" : "L"} ${x(i)} ${y(p.nav_paise)}`).join(" ");
}

function NavChart({ runId, steps }: { runId: string; steps: number }) {
  const state = useLoad(() => get<Portfolio>(`/paper/runs/${runId}/portfolio`), `nav-chart:${runId}:${steps}`);
  if (steps === 0) return null; // no historical data yet -- show nothing rather than an empty chart
  return (
    <Loading state={state}>
      {(book) => {
        const points = book.history ?? [];
        if (points.length < 2) return null;
        const width = 640;
        const height = 72;
        const d = navPath(points, width, height, 8);
        if (!d) return null;
        return (
          <figure style={{ margin: "0 0 1rem" }}>
            <svg viewBox={`0 0 ${width} ${height}`} width="100%" height={height} role="img" aria-label="NAV over sessions">
              <path d={d} fill="none" stroke="var(--accent)" strokeWidth={1.5} />
            </svg>
            <figcaption className="context">
              NAV across {points[0].session} to {points[points.length - 1].session} -- simulated, not forward
              evidence.
            </figcaption>
          </figure>
        );
      }}
    </Loading>
  );
}

type ActivityItem = { at: string; source: "Risk" | "Critic" | "Validator"; label: string; detail: string };

/** Merges this run's already-published evidence -- risk-gate transitions, Critic findings,
 * promotion events -- into one chronological feed. Not a new source of truth: every row here
 * is also visible in full in Portfolio & Risk, Research Lab or the Approval Centre; this just
 * answers "what have the agents been doing lately" without opening three tabs. */
export function buildActivity(
  riskEvents: Status["risk_events"],
  findings: Finding[],
  promotions: PromotionEvent[],
): ActivityItem[] {
  const items: ActivityItem[] = [
    ...riskEvents.map((e) => ({
      at: e.at,
      source: "Risk" as const,
      label: `${e.from_state} → ${e.to_state}`,
      detail: `${e.code}: ${e.reason} (${e.actor})`,
    })),
    ...findings.map((f) => ({
      at: f.created_at,
      source: "Critic" as const,
      label: f.category,
      detail: f.observation,
    })),
    ...promotions.map((p) => ({
      at: p.at,
      source: "Validator" as const,
      label: p.event === "approved" ? "Promotion approved" : "Promotion rolled back",
      detail: p.note ? `${p.reviewed_by} -- ${p.note}` : p.reviewed_by,
    })),
  ];
  return items.sort((a, b) => (a.at < b.at ? 1 : a.at > b.at ? -1 : 0)).slice(0, 15);
}

function AgentActivity({ status, version }: { status: Status; version: number }) {
  const state = useLoad(
    async () => ({
      findings: await get<Finding[]>("/research/findings"),
      promotions: await get<PromotionEvent[]>("/promotion/history"),
    }),
    `agent-activity:${version}`,
  );
  return (
    <Panel labelledBy="agent-activity">
      <h2 id="agent-activity">Agent activity</h2>
      <p className="context">
        Risk-gate transitions, Critic findings and promotion events, merged into one read-only timeline.
        Full detail for each lives in Portfolio &amp; Risk, Research Lab or the Approval Centre.
      </p>
      <Loading state={state}>
        {({ findings, promotions }) => {
          const items = buildActivity(status.risk_events, findings, promotions);
          return items.length === 0 ? (
            <p>No agent activity recorded yet.</p>
          ) : (
            <Table head={["When", "Source", "Event", "Detail"]}>
              {items.map((item, i) => (
                <tr key={`${item.source}:${item.at}:${i}`}>
                  <td>{item.at.slice(0, 19)}</td>
                  <td>
                    <Badge>{item.source}</Badge>
                  </td>
                  <td>{item.label}</td>
                  <td>{item.detail}</td>
                </tr>
              ))}
            </Table>
          );
        }}
      </Loading>
    </Panel>
  );
}

export function CommandCentre({ run, status, act, busy, version }: Props) {
  const history = useLoad(
    async () => ({
      datasets: await get<Dataset[]>("/datasets"),
      research: await get<ResearchRun[]>("/runs"),
    }),
    `history:${version}`,
  );
  const riskTone: Tone = status.risk_state === "RUNNING" ? "positive" : status.risk_state === "HALTED" ? "danger" : "warning";
  return (
    <>
      <Panel labelledBy="paper">
        <h2 id="paper">Current paper run</h2>
        {run ? (
          <>
            <StatGrid>
              <Stat label="Risk status" value={status.risk_state} tone={riskTone} />
              <Stat label="NAV" value={rupees(run.nav_paise)} />
              <Stat label="Cash" value={rupees(run.cash_paise)} />
              <Stat
                label="Drawdown"
                value={percent(run.drawdown)}
                tone={run.drawdown > 0.05 ? "danger" : run.drawdown > 0.02 ? "warning" : "neutral"}
              />
              <Stat label="Progress" value={`${run.steps} / ${run.total_steps} sessions`} />
            </StatGrid>
            <NavChart runId={run.id} steps={run.steps} />
            <dl>
              <dt>Run</dt>
              <dd>
                <code>{run.id}</code>
              </dd>
              <dt>Active baseline</dt>
              <dd>{run.strategy_id}</dd>
              <dt>Risk policy</dt>
              <dd>{run.policy_id}</dd>
              <dt>Progress</dt>
              <dd>
                <progress value={run.steps} max={run.total_steps} aria-label="Sessions processed" />{" "}
                {run.steps} of {run.total_steps} sessions
              </dd>
              <dt>Latest job</dt>
              <dd>
                {run.latest_job
                  ? `${run.latest_job.status}: ${run.latest_job.completed} of ${run.latest_job.requested} sessions`
                  : "none yet"}
              </dd>
            </dl>
          </>
        ) : (
          <StatGrid>
            <Stat label="Risk status" value={status.risk_state} tone={riskTone} />
          </StatGrid>
        )}
        {run ? (
          <p>
            {[1, 5, 20].map((sessions) => (
              <button
                key={sessions}
                disabled={busy || run.steps >= run.total_steps}
                onClick={() => act(() => post(`/paper/runs/${run.id}/advance`, { sessions }))}
              >
                Advance {sessions} session{sessions > 1 && "s"}
              </button>
            ))}{" "}
            {busy && <span role="status">Working…</span>}
          </p>
        ) : (
          <p>No paper run yet. Start one from a dataset below.</p>
        )}
      </Panel>

      <AgentActivity status={status} version={version} />

      <Loading state={history}>
        {({ datasets, research }) => (
          <>
            {datasets.length === 0 && research.length === 0 && (
              <Panel labelledBy="onboarding" className="empty-state">
                <h2 id="onboarding">First run</h2>
                <p>
                  Nothing has been generated yet. Create a synthetic demo dataset from the CLI, then reload this
                  page: <code>uv run edgeloop data generate-synthetic</code>, then <code>uv run edgeloop paper
                  demo</code> for a ready-made paper run, or open one from a dataset below once it appears.
                </p>
              </Panel>
            )}
            <Panel labelledBy="datasets">
              <h2 id="datasets">Datasets</h2>
              {datasets.length === 0 ? (
                <p>
                  No datasets yet. Run <code>uv run edgeloop paper demo</code>, then reload.
                </p>
              ) : (
                <Table head={["Snapshot", "Source", "As of", "Bars", "Data warnings", "Actions"]}>
                  {datasets.map((d) => (
                    <tr key={d.id}>
                      <td>
                        <code>{d.id.slice(0, 12)}</code> <Badge>{d.kind}</Badge>
                      </td>
                      <td>{d.provider_id}</td>
                      <td>{d.as_of}</td>
                      <td>{d.row_counts.bars}</td>
                      <td>
                        {Object.entries(d.warning_counts)
                          .map(([code, count]) => `${code} ${count}`)
                          .join(", ") || "none"}
                      </td>
                      <td>
                        <button
                          disabled={busy}
                          onClick={() => act(() => post("/paper/runs", { dataset_id: d.id }))}
                        >
                          Open paper run
                        </button>
                      </td>
                    </tr>
                  ))}
                </Table>
              )}
            </Panel>
            {research[0] && (
              <Panel labelledBy="research">
                <h2 id="research">
                  Latest research replay <Badge>HISTORICAL · {research[0].data_kind}</Badge>
                </h2>
                <p>No risk gate is applied to replays. This is not paper trading or performance.</p>
                <p>
                  {research[0].strategy_id}: {research[0].summary.sessions} sessions,{" "}
                  {rupees(research[0].summary.start_nav_paise)} → {rupees(research[0].summary.end_nav_paise)},
                  max drawdown {percent(research[0].summary.max_drawdown)}
                </p>
              </Panel>
            )}
          </>
        )}
      </Loading>
    </>
  );
}
