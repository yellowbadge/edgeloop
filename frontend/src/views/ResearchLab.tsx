import { useState } from "react";
import { get, type Finding, type ModelVersion, type ShadowRun, type ShadowSummary, type Trial } from "../api";
import { Badge, Loading, Panel, Table, rupees, useLoad } from "../common";

// Mirrors trader.experiments.MAX_TRIALS_PER_GENERATION -- a declared budget, not data from an endpoint.
const MAX_TRIALS_PER_GENERATION = 20;

function ModelVersions({ version }: { version: number }) {
  const state = useLoad(() => get<ModelVersion[]>("/research/models"), `models:${version}`);
  return (
    <Loading state={state}>
      {(models) => (
        <Panel>
          <h2>Model versions ({models.length})</h2>
          {models.length === 0 ? (
            <p>No model versions registered yet.</p>
          ) : (
            <Table head={["Id", "Kind", "Dataset", "Config hash", "Artifact hash", "Created"]}>
              {models.map((m) => (
                <tr key={m.id}>
                  <td>{m.id.slice(0, 8)}</td>
                  <td>{m.kind}</td>
                  <td>{m.dataset_snapshot_id.slice(0, 8)}</td>
                  <td>{m.config_hash.slice(0, 8)}</td>
                  <td>{m.artifact_hash.slice(0, 8)}</td>
                  <td>{m.created_at}</td>
                </tr>
              ))}
            </Table>
          )}
        </Panel>
      )}
    </Loading>
  );
}

function Findings({ version }: { version: number }) {
  const state = useLoad(() => get<Finding[]>("/research/findings"), `findings:${version}`);
  return (
    <Loading state={state}>
      {(findings) => (
        <Panel>
          <h2>Critic findings ({findings.length})</h2>
          {findings.length === 0 ? (
            <p>No Critic findings recorded yet. Run a generation to produce some.</p>
          ) : (
            <Table head={["Category", "Paper run", "As of", "Samples", "Observation", "Pattern", "Uncertainty", "Decisions"]}>
              {findings.map((f) => (
                <tr key={f.id}>
                  <td>{f.category}</td>
                  <td>{f.paper_run_id.slice(0, 8)}</td>
                  <td>{f.as_of}</td>
                  <td>{f.sample_count}</td>
                  <td>{f.observation}</td>
                  <td>{f.pattern ?? "— observation only, no hypothesis drawn —"}</td>
                  <td>{f.uncertainty}</td>
                  <td>{f.decision_ids.length} linked</td>
                </tr>
              ))}
            </Table>
          )}
        </Panel>
      )}
    </Loading>
  );
}

// A number that survived JSON (so never NaN/Infinity -- those can't round-trip through JSON and the
// backend converts the one field that can legitimately be non-finite, turnover_ratio, to null before
// storing), or null if the field was missing, null, or not a number at all. Guards against malformed
// or partially-shaped metrics blobs rather than assuming the documented shape always holds.
function finite(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

// metrics_json stores percentage-point and percent figures as plain numbers (e.g. 2.5 means "2.5%"),
// not 0..1 fractions -- unlike common.tsx's `percent()`, which expects a fraction. Reusing `percent()`
// here would silently rescale every figure by 100x, so this view keeps its own formatter instead.
function pct(value: number | null, digits = 2): string {
  if (value === null) return "—";
  const sign = value > 0 ? "+" : "";
  return `${sign}${value.toFixed(digits)}%`;
}

function pp(value: number | null, digits = 2): string {
  if (value === null) return "—";
  const sign = value > 0 ? "+" : "";
  return `${sign}${value.toFixed(digits)} pp`;
}

function ratio(value: number | null): string {
  return value === null ? "n/a — champion made no trades in this window" : value.toFixed(2);
}

// Mirrors configs/experiments/evaluation_gates.synthetic.yaml -- the fixed profile every synthetic
// trial in this lab is judged against. Not fetched from an endpoint (there is none); displayed here
// so a reviewer can see the threshold a figure was judged against, not just the figure itself.
const GATES_PROFILE: { key: string; label: string; metricKey: string; threshold: string }[] = [
  { key: "min_oos_years", label: "Out-of-sample history", metricKey: "oos_years", threshold: "≥ 1.0 years" },
  {
    key: "min_matured_decisions",
    label: "Matured weekly decisions",
    metricKey: "matured_decisions",
    threshold: "≥ 20",
  },
  {
    key: "max_drawdown_worsening_pp",
    label: "Drawdown worsening",
    metricKey: "drawdown_worsening_pp",
    threshold: "≤ 1.00 pp",
  },
  { key: "max_turnover_ratio", label: "Turnover ratio", metricKey: "turnover_ratio", threshold: "≤ 1.00" },
  {
    key: "min_stressed_excess_return_pct",
    label: "Stressed excess return",
    metricKey: "stressed_excess_return_pct",
    threshold: "≥ 0.00%",
  },
  {
    key: "min_point_estimate_pct",
    label: "Excess return point estimate",
    metricKey: "excess_return_pct",
    threshold: "≥ 2.00%",
  },
  {
    key: "materiality_margin_pct",
    label: "Confidence lower bound",
    metricKey: "excess_lower_bound_pct",
    threshold: "> 0.00% (95% one-sided, Holm-adjusted)",
  },
];

const PENDING_STATUSES = new Set(["registered", "running"]);

/** Champion-vs-challenger scorecard for one trial. Never implies PASSED from the absence of data. */
export function MetricsComparison({ trial }: { trial: Trial }) {
  if (PENDING_STATUSES.has(trial.status)) {
    return (
      <p>
        <Badge>PENDING</Badge> Trial {trial.trial_id.slice(0, 8)} is registered but not yet evaluated. Run{" "}
        <code>research generation-evaluate</code> for this generation to produce a verdict.
      </p>
    );
  }
  if (!trial.metrics) {
    return (
      <p role="alert">
        Trial {trial.trial_id.slice(0, 8)} is marked {trial.status} but has no stored metrics. Treat this as
        unavailable, not as a result -- do not infer a verdict.
      </p>
    );
  }
  const m = trial.metrics;
  const failed = new Set(trial.failed_gates ?? []);
  const excessReturn = finite(m.excess_return_pct);
  const stressedExcess = finite(m.stressed_excess_return_pct);
  const lowerBound = finite(m.excess_lower_bound_pct);
  const drawdownDelta = finite(m.drawdown_worsening_pp);
  const turnoverRatio = finite(m.turnover_ratio);
  const oosYears = finite(m.oos_years);
  const maturedDecisions = finite(m.matured_decisions);
  const metricValue: Record<string, number | null> = {
    oos_years: oosYears,
    matured_decisions: maturedDecisions,
    drawdown_worsening_pp: drawdownDelta,
    turnover_ratio: turnoverRatio,
    stressed_excess_return_pct: stressedExcess,
    excess_return_pct: excessReturn,
    excess_lower_bound_pct: lowerBound,
  };
  return (
    <div>
      <p>
        <Badge>{trial.status.toUpperCase()}</Badge>{" "}
        {trial.status === "inconclusive" &&
          "Insufficient evidence for a verdict either way -- not a judgement on performance."}
        {trial.status === "rejected" && "Failed integrity, evidence or a guardrail -- see the gate table below."}
        {trial.status === "passed" && "Cleared every gate at this trial's Holm-adjusted confidence level."}
        {trial.status === "abandoned" && "Withdrawn before a verdict was reached."}
      </p>
      {/* The terminal Metrics the Validator stores never carries the raw per-arm series, only the
          challenger-vs-champion comparisons below -- so there is no "champion arm / challenger arm"
          column to add here without inventing figures the API never returned. */}
      <Table head={["Metric", "Challenger vs champion"]} caption="Comparison, base-cost arms">
        <tr>
          <td>Excess return (annualized)</td>
          <td>{pct(excessReturn)}</td>
        </tr>
        <tr>
          <td>Stressed excess return (+15 bps/side)</td>
          <td>{pct(stressedExcess)}</td>
        </tr>
        <tr>
          <td>Confidence lower bound (one-sided, Holm-adjusted)</td>
          <td>{pct(lowerBound)}</td>
        </tr>
        <tr>
          <td>Max drawdown worsening</td>
          <td>{pp(drawdownDelta)}</td>
        </tr>
        <tr>
          <td>Turnover ratio (challenger / champion)</td>
          <td>{ratio(turnoverRatio)}</td>
        </tr>
        <tr>
          <td>Window</td>
          <td>
            {maturedDecisions ?? "—"} matured weekly decisions over {oosYears?.toFixed(2) ?? "—"} out-of-sample years
          </td>
        </tr>
      </Table>
      <Table
        head={["Gate", "Threshold", "Outcome"]}
        caption="Evaluation profile (configs/experiments/evaluation_gates.synthetic.yaml) -- synthetic research only"
      >
        {GATES_PROFILE.map((gate) => {
          const observed = metricValue[gate.metricKey] ?? null;
          const breached = failed.has(gate.key);
          return (
            <tr key={gate.key}>
              <td>{gate.label}</td>
              <td>{gate.threshold}</td>
              <td>
                {breached ? "✗ breached" : "✓ within limit"} (observed:{" "}
                {gate.metricKey === "turnover_ratio" ? ratio(observed) : observed?.toFixed(2) ?? "—"})
              </td>
            </tr>
          );
        })}
      </Table>
    </div>
  );
}

function GenerationExperiments({ generationId, version }: { generationId: string; version: number }) {
  const state = useLoad(
    () => get<Trial[]>(`/research/experiments?generation_id=${generationId}`),
    `experiments:${generationId}:${version}`,
  );
  return (
    <Loading state={state}>
      {(trials) => (
        <Panel>
          <h3>
            Generation {generationId.slice(0, 12)} · {trials.length} / {MAX_TRIALS_PER_GENERATION} trials used
          </h3>
          {trials.length === 0 ? (
            <p>No trials registered in this generation.</p>
          ) : (
            <Table
              head={["Trial", "Status", "Field changed", "Old -> new", "Window", "Failed gates", "Reviewed by"]}
              caption="Verdicts are synthetic-research only; none authorizes promotion or activation."
            >
              {trials.map((t) => (
                <tr key={t.trial_id}>
                  <td>{t.trial_id.slice(0, 8)}</td>
                  <td>
                    <Badge>{t.status}</Badge>
                  </td>
                  <td>{t.hypothesis?.field ?? "—"}</td>
                  <td>
                    {t.hypothesis ? `${t.hypothesis.old_value} -> ${t.hypothesis.new_value}` : "—"}
                  </td>
                  <td>
                    {t.window_start ?? "—"} … {t.window_end ?? "—"}
                  </td>
                  <td>{t.failed_gates?.join(", ") ?? "—"}</td>
                  <td>{t.reviewed_by ?? "unreviewed"}</td>
                </tr>
              ))}
            </Table>
          )}
          {trials.map((t) => (
            <MetricsComparison key={t.trial_id} trial={t} />
          ))}
        </Panel>
      )}
    </Loading>
  );
}

function Generations({ version }: { version: number }) {
  const state = useLoad(() => get<string[]>("/research/generations"), `generations:${version}`);
  const [chosen, setChosen] = useState("");
  return (
    <Loading state={state}>
      {(generations) => (
        <Panel>
          <h2>Strategy generations ({generations.length})</h2>
          <p>The rule-based strategy remains champion throughout. Nothing here activates or promotes a challenger.</p>
          {generations.length === 0 ? (
            <p>No generations run yet.</p>
          ) : (
            <>
              <label>
                Generation{" "}
                <select value={chosen || generations[0]} onChange={(e) => setChosen(e.target.value)}>
                  {generations.map((g) => (
                    <option key={g} value={g}>
                      {g}
                    </option>
                  ))}
                </select>
              </label>
              <GenerationExperiments generationId={chosen || generations[0]} version={version} />
            </>
          )}
        </Panel>
      )}
    </Loading>
  );
}

// M5 Section 2: D-10's shadow minimum (13 weekly reviews, 30 matured decisions) is still only a
// proposal -- displayed here, against the session count, purely as information, never as a gate.
const D10_WEEKLY_REVIEWS_PROPOSED = 13;
const D10_MATURED_DECISIONS_PROPOSED = 30;

function ShadowDetail({ summary, version }: { summary: ShadowSummary; version: number }) {
  const state = useLoad(
    () => get<ShadowRun>(`/research/shadow/${summary.shadow_run_id}`),
    `shadow-detail:${summary.shadow_run_id}:${version}`,
  );
  return (
    <Loading state={state}>
      {(run) => (
        <Panel>
          <p className="context">
            <Badge>{run.label}</Badge>
          </p>
          <p>{run.steps.length} session(s) shadowed so far.</p>
          <p>
            Each arm's own weekly-review and matured-decision counts (never the session count above,
            which can span several sessions per review) against D-10's still-unapproved proposal of{" "}
            {D10_WEEKLY_REVIEWS_PROPOSED} weekly reviews / {D10_MATURED_DECISIONS_PROPOSED} matured decisions
            -- informational only, this gates nothing here, and no action is available from this view:
          </p>
          <Table head={["Arm", "Weekly reviews", "Matured decisions", "Max drawdown", "Turnover ratio"]}>
            <tr>
              <td>Champion</td>
              <td>
                {run.champion_weekly_reviews} / {D10_WEEKLY_REVIEWS_PROPOSED}
              </td>
              <td>
                {run.champion_matured_decisions} / {D10_MATURED_DECISIONS_PROPOSED}
              </td>
              <td>{run.champion_max_drawdown_pct.toFixed(2)}%</td>
              <td>{run.champion_turnover_ratio.toFixed(3)}</td>
            </tr>
            <tr>
              <td>Challenger</td>
              <td>
                {run.challenger_weekly_reviews} / {D10_WEEKLY_REVIEWS_PROPOSED}
              </td>
              <td>
                {run.challenger_matured_decisions} / {D10_MATURED_DECISIONS_PROPOSED}
              </td>
              <td>{run.challenger_max_drawdown_pct.toFixed(2)}%</td>
              <td>{run.challenger_turnover_ratio.toFixed(3)}</td>
            </tr>
          </Table>
          {run.steps.length === 0 ? (
            <p>No sessions advanced yet. Use the CLI (`edgeloop shadow advance`) to advance this run.</p>
          ) : (
            <Table head={["Session", "Champion NAV", "Champion risk", "Challenger NAV", "Challenger risk"]}>
              {run.steps.map((s) => (
                <tr key={s.session}>
                  <td>{s.session}</td>
                  <td>{rupees(s.champion_nav_paise)}</td>
                  <td>{s.champion_risk_state}</td>
                  <td>{rupees(s.challenger_nav_paise)}</td>
                  <td>{s.challenger_risk_state}</td>
                </tr>
              ))}
            </Table>
          )}
          {run.closed && (
            <p>
              <Badge>CLOSED</Badge> {run.close_reason ?? "no reason recorded"}
            </p>
          )}
        </Panel>
      )}
    </Loading>
  );
}

function Shadows({ version }: { version: number }) {
  const state = useLoad(() => get<ShadowSummary[]>("/research/shadow"), `shadow-list:${version}`);
  const [chosen, setChosen] = useState("");
  return (
    <Loading state={state}>
      {(runs) => (
        <Panel>
          <h2>Shadow runs ({runs.length})</h2>
          <p className="context">
            <Badge>SIMULATED SHADOW</Badge> Historical replay of a PASSED trial's own champion and challenger over
            already-known synthetic sessions, never forward evidence. Only the CLI (<code>edgeloop shadow
            start/advance/close</code>) can start, advance or close a run -- nothing here does.
          </p>
          {runs.length === 0 ? (
            <p>No shadow runs started yet.</p>
          ) : (
            <>
              <Table head={["Shadow run", "Trial", "Dataset", "Window start", "Closed", "Created"]}>
                {runs.map((r) => (
                  <tr key={r.shadow_run_id}>
                    <td>{r.shadow_run_id.slice(0, 12)}</td>
                    <td>{r.trial_id.slice(0, 8)}</td>
                    <td>{r.dataset_snapshot_id.slice(0, 8)}</td>
                    <td>{r.window_start_session}</td>
                    <td>{r.closed ? "yes" : "no"}</td>
                    <td>{r.created_at}</td>
                  </tr>
                ))}
              </Table>
              <label>
                Shadow run{" "}
                <select value={chosen || runs[0].shadow_run_id} onChange={(e) => setChosen(e.target.value)}>
                  {runs.map((r) => (
                    <option key={r.shadow_run_id} value={r.shadow_run_id}>
                      {r.shadow_run_id.slice(0, 12)}
                    </option>
                  ))}
                </select>
              </label>
              <ShadowDetail
                summary={runs.find((r) => r.shadow_run_id === (chosen || runs[0].shadow_run_id)) ?? runs[0]}
                version={version}
              />
            </>
          )}
        </Panel>
      )}
    </Loading>
  );
}

export function ResearchLab({ version }: { version: number }) {
  return (
    <>
      <p className="context">
        <Badge>SYNTHETIC DATA ONLY</Badge> Read-only research diagnostics. A synthetic PASS does not establish
        real-world profitability or authorize promotion -- only a human approves that, elsewhere, bound to exact
        hashes.
      </p>
      <ModelVersions version={version} />
      <Findings version={version} />
      <Generations version={version} />
      <Shadows version={version} />
    </>
  );
}
