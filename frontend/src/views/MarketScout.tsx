import { useState } from "react";
import { get, type Decision, type Scout } from "../api";
import { Badge, Loading, Panel, Table, percent, useLoad, type Tone } from "../common";

const number = (value: unknown) => (typeof value === "number" ? value : null);

function riskTone(d: Decision): Tone {
  if (d.action === "BLOCKED" || d.risk_outcome === "rejected") return "danger";
  if (d.risk_outcome === "approved") return "positive";
  return "neutral";
}

function Setups({ title, items }: { title: string; items: Decision[] }) {
  return (
    <Panel>
      <h2>
        {title} ({items.length})
      </h2>
      {items.length > 0 && (
        <Table head={["Rank", "Name", "Action", "Reason", "Momentum", "Vs trend", "Volatility", "Risk verdict", "Order"]}>
          {items.map((d) => (
            <tr key={d.decision_id}>
              <td>{d.rank ?? "—"}</td>
              <td>{d.instrument_id}</td>
              <td>{d.action}</td>
              <td>{d.reason_code}</td>
              <td>{percent(number(d.detail.mom_126_5))}</td>
              <td>{percent(number(d.detail.trend_100))}</td>
              <td>{percent(number(d.detail.vol_60))}</td>
              <td>
                <Badge tone={riskTone(d)}>
                  {d.risk_outcome === "not_applicable" ? "—" : d.risk_outcome} {d.risk_codes.join(", ")}
                </Badge>
              </td>
              <td>{d.order_status ?? "—"}</td>
            </tr>
          ))}
        </Table>
      )}
    </Panel>
  );
}

export function MarketScout({ runId, version }: { runId: string; version: number }) {
  const [session, setSession] = useState("");
  const query = session ? `?session=${session}` : "";
  const state = useLoad(() => get<Scout>(`/paper/runs/${runId}/scout${query}`), `${runId}${query}:${version}`);
  return (
    <Loading state={state}>
      {(scout) => {
        if (!scout.session) return <p>No decision date yet. Advance the run to the end of a week.</p>;
        const rejected = (d: Decision) => d.action === "BLOCKED" || d.risk_outcome === "rejected";
        const setups = scout.items.filter((d) => !rejected(d));
        return (
          <>
            <label>
              Decision date{" "}
              <select value={scout.session} onChange={(e) => setSession(e.target.value)}>
                {[...scout.sessions].reverse().map((s) => (
                  <option key={s}>{s}</option>
                ))}
              </select>
            </label>
            <p>A rank rule has no calibrated probability, so no confidence is shown.</p>
            <Setups title="Ranked setups" items={setups} />
            <Setups title="Rejected and blocked" items={scout.items.filter(rejected)} />
          </>
        );
      }}
    </Loading>
  );
}
