import { useState } from "react";
import { get, type Journal, type Trace } from "../api";
import { Loading, Panel, Table, percent, rupees, useLoad } from "../common";

const PAGE = 25;

function Timeline({ id, version }: { id: string; version: number }) {
  const state = useLoad(() => get<Trace>(`/paper/decisions/${id}`), `${id}:${version}`);
  return (
    <Loading state={state}>
      {({ decision, events, ledger, outcome, run }) => (
        <Panel labelledBy="trace">
          <h2 id="trace">
            {decision.instrument_id} on {decision.session}: {decision.action} ({decision.reason_code})
          </h2>
          <ol>
            <li>
              Signal from data available {decision.detail.data_available_at ?? "—"}; held {decision.current_shares},
              target {decision.target_shares}. Strategy {decision.detail.strategy_id}.
            </li>
            <li>
              Risk verdict: {decision.risk_outcome} {decision.risk_codes.join(", ")} (asked {decision.requested},
              approved {decision.approved}).
            </li>
            {events.map((e, i) => (
              <li key={i}>
                {e.session} {e.status}
                {e.filled > 0 && ` ${e.filled} at ${rupees(e.price_paise ?? 0)}`} {e.reason} <small>{e.actor}</small>
              </li>
            ))}
            <li>
              {outcome
                ? `Five-session price outcome ${percent(outcome.forward_return)}, known ${outcome.available_at}.`
                : "Outcome not yet observable."}
            </li>
          </ol>
          {ledger.length > 0 && (
            <Table head={["Entry", "Session", "Type", "Shares", "Cash"]} caption="Ledger entries and charges">
              {ledger.map((e) => (
                <tr key={e.sequence}>
                  <td>{e.sequence}</td>
                  <td>{e.session}</td>
                  <td>{e.event_type}</td>
                  <td>{e.shares_delta}</td>
                  <td>{rupees(e.cash_delta_paise)}</td>
                </tr>
              ))}
            </Table>
          )}
          <p>
            <small>
              Snapshot {run.dataset_snapshot_id?.slice(0, 12)} · config {run.config_hash?.slice(0, 12)} · policy{" "}
              {run.policy_hash?.slice(0, 12)} · code {run.code_hash?.slice(0, 12)}
            </small>
          </p>
        </Panel>
      )}
    </Loading>
  );
}

export function TradeJournal({ runId, version }: { runId: string; version: number }) {
  const [query, setQuery] = useState("");
  const [offset, setOffset] = useState(0);
  const [selected, setSelected] = useState("");
  const path = `/paper/runs/${runId}/journal?q=${encodeURIComponent(query)}&limit=${PAGE}&offset=${offset}`;
  const state = useLoad(() => get<Journal>(path), `${path}:${version}`);
  return (
    <>
      <label>
        Search (name, action, verdict, reason, date){" "}
        <input
          type="search"
          value={query}
          maxLength={100}
          onChange={(e) => {
            setQuery(e.target.value);
            setOffset(0);
          }}
        />
      </label>
      {selected && <Timeline id={selected} version={version} />}
      <Loading state={state}>
        {(journal) => (
          <Panel>
            <Table
              head={["Date", "Name", "Action", "Reason", "Risk verdict", "Order", "Actions"]}
              caption={`${journal.total} decisions, newest first`}
            >
              {journal.items.map((d) => (
                <tr key={d.decision_id}>
                  <td>{d.session}</td>
                  <td>{d.instrument_id}</td>
                  <td>{d.action}</td>
                  <td>{d.reason_code}</td>
                  <td>
                    {d.risk_outcome === "not_applicable" ? "—" : d.risk_outcome} {d.risk_codes.join(", ")}
                  </td>
                  <td>{d.order_status ?? "—"}</td>
                  <td>
                    <button onClick={() => setSelected(d.decision_id)}>Trace</button>
                  </td>
                </tr>
              ))}
            </Table>
            <button disabled={offset === 0} onClick={() => setOffset(offset - PAGE)}>
              Newer
            </button>
            <button disabled={offset + PAGE >= journal.total} onClick={() => setOffset(offset + PAGE)}>
              Older
            </button>
          </Panel>
        )}
      </Loading>
    </>
  );
}
