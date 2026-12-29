import { useState } from "react";
import { get, type Champion, type Eligibility, type PromotionEvent, type ShadowSummary } from "../api";
import { Badge, Loading, Panel, Table, useLoad } from "../common";

function EventRow({ e }: { e: PromotionEvent }) {
  return (
    <tr>
      <td>{e.at.slice(0, 19)}</td>
      <td>
        <Badge tone={e.event === "approved" ? "positive" : "warning"}>{e.event}</Badge>
      </td>
      <td>
        <code>{e.promotion_id.slice(0, 10)}</code>
      </td>
      <td>
        <code>{e.shadow_run_id.slice(0, 10)}</code>
      </td>
      <td>
        <code>{(e.prior_champion_config_hash ?? "—").slice(0, 10)}</code> →{" "}
        <code>{(e.new_champion_config_hash ?? "—").slice(0, 10)}</code>
      </td>
      <td>{e.reviewed_by}</td>
      <td>{e.note ?? "—"}</td>
    </tr>
  );
}

function EligibilityCheck({ shadowRunId }: { shadowRunId: string }) {
  const [result, setResult] = useState<Eligibility | null>(null);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState("");
  const run = async () => {
    setBusy(true);
    setFailure("");
    setResult(null);
    try {
      setResult(await get<Eligibility>(`/promotion/shadow/${shadowRunId}/eligibility`));
    } catch (error) {
      setFailure((error as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <div>
      <button onClick={run} disabled={busy}>
        {busy ? "Re-deriving eligibility…" : "Check eligibility"}
      </button>
      <p className="context">
        Independently re-derives this trial's eligibility and this shadow run's own reproducibility from
        scratch -- it never trusts a stored verdict, and it writes nothing. Re-running the full backtest
        may take a few seconds.
      </p>
      {failure && <p role="alert">Could not check eligibility: {failure}</p>}
      {result && (
        <p role={result.eligible ? "status" : "alert"}>
          <Badge tone={result.eligible ? "positive" : "danger"}>{result.eligible ? "ELIGIBLE" : "BLOCKED"}</Badge>{" "}
          {result.eligible
            ? result.reproduced
              ? "This trial is genuinely eligible and this shadow run's history reproduces."
              : `Eligible, but this shadow run's own recorded history does not currently reproduce: ${result.reproducibility_reasons.join("; ")}`
            : result.reason}
        </p>
      )}
    </div>
  );
}

function Shadows({ version }: { version: number }) {
  const state = useLoad(() => get<ShadowSummary[]>("/research/shadow"), `approval-shadows:${version}`);
  const [chosen, setChosen] = useState("");
  return (
    <Loading state={state}>
      {(runs) => {
        const closed = runs.filter((r) => r.closed);
        return (
          <Panel labelledBy="eligibility">
            <h2 id="eligibility">Eligibility of a closed shadow run</h2>
            {closed.length === 0 ? (
              <p>
                No closed shadow run exists yet. A shadow run must be started and closed with the CLI
                (<code>edgeloop shadow start</code>, <code>edgeloop shadow advance</code>,{" "}
                <code>edgeloop shadow close</code>) before it can be checked here.
              </p>
            ) : (
              <>
                <label>
                  Shadow run{" "}
                  <select value={chosen || closed[0].shadow_run_id} onChange={(e) => setChosen(e.target.value)}>
                    {closed.map((r) => (
                      <option key={r.shadow_run_id} value={r.shadow_run_id}>
                        {r.shadow_run_id.slice(0, 12)} · {r.label}
                      </option>
                    ))}
                  </select>
                </label>
                <EligibilityCheck shadowRunId={chosen || closed[0].shadow_run_id} />
              </>
            )}
          </Panel>
        );
      }}
    </Loading>
  );
}

export function ApprovalCentre({ version }: { version: number }) {
  const champion = useLoad(() => get<Champion>("/promotion/current"), `champion:${version}`);
  const history = useLoad(() => get<PromotionEvent[]>("/promotion/history"), `promotion-history:${version}`);
  return (
    <>
      <p className="context">
        <Badge tone="warning">READ-ONLY</Badge> Approval, rollback and activation are deliberately not
        reachable from this page or any API route. They are CLI-only, human-bound acts, each requiring a
        separate explicit invocation -- this view only shows the evidence those acts depend on.
      </p>

      <Panel labelledBy="champion">
        <h2 id="champion">Active champion</h2>
        <Loading state={champion}>
          {(c) =>
            c.config_hash === null ? (
              <p>
                <Badge>NO PROMOTION</Badge> No promotion has ever been approved. The rule-based baseline
                strategy remains champion.
              </p>
            ) : (
              <p>
                <Badge tone={c.resolvable ? "positive" : "danger"}>
                  {c.resolvable ? "RESOLVED" : "UNRESOLVED"}
                </Badge>{" "}
                Config hash <code>{c.config_hash.slice(0, 16)}</code>
                {!c.resolvable && c.detail && <> -- {c.detail}</>}
              </p>
            )
          }
        </Loading>
      </Panel>

      <Shadows version={version} />

      <Panel labelledBy="history">
        <h2 id="history">Promotion history</h2>
        <Loading state={history}>
          {(events) =>
            events.length === 0 ? (
              <p>No promotion has ever been approved or rolled back. This append-only log is empty.</p>
            ) : (
              <Table
                head={["When", "Event", "Promotion", "Shadow run", "Champion hash", "By", "Note"]}
                caption="Full append-only history, oldest first -- nothing here is edited or deleted"
              >
                {events.map((e, i) => (
                  <EventRow key={`${e.promotion_id}:${e.event}:${i}`} e={e} />
                ))}
              </Table>
            )
          }
        </Loading>
      </Panel>

      <Panel labelledBy="cli">
        <h2 id="cli">Human actions (CLI only)</h2>
        <p>
          These three acts are each a separate, explicit human action and are never available from this
          page. Run them from a terminal with <code>edgeloop</code> on the path:
        </p>
        <Table head={["Action", "Command"]}>
          <tr>
            <td>Approve a closed, eligible shadow run</td>
            <td>
              <code>edgeloop promotion approve &lt;shadow_run_id&gt; --note "&lt;why&gt;"</code>
            </td>
          </tr>
          <tr>
            <td>Roll back the most recent promotion</td>
            <td>
              <code>edgeloop promotion rollback &lt;promotion_id&gt; --reason "&lt;why&gt;"</code>
            </td>
          </tr>
          <tr>
            <td>Activate the champion in one new paper run</td>
            <td>
              <code>edgeloop promotion activate</code>
            </td>
          </tr>
        </Table>
      </Panel>
    </>
  );
}
