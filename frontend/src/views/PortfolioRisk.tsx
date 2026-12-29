import { useState } from "react";
import { get, post, type Portfolio, type Status } from "../api";
import { Loading, Panel, Stat, StatGrid, Table, percent, rupees, useLoad, type Act, type Tone } from "../common";

const COMMANDS = {
  RUNNING: ["pause", "halt"],
  PAUSED: ["resume", "halt"],
  RISK_REVIEW: ["resume", "halt"],
  HALTED: ["reset"],
} as const;

type Props = { runId: string; status: Status; act: Act; busy: boolean; version: number };

export function PortfolioRisk({ runId, status, act, busy, version }: Props) {
  const [reason, setReason] = useState("");
  const state = useLoad(() => get<Portfolio>(`/paper/runs/${runId}/portfolio`), `${runId}:${version}`);
  const ready = !busy && reason.trim().length >= 3;
  const riskTone: Tone =
    status.risk_state === "RUNNING" ? "positive" : status.risk_state === "HALTED" ? "danger" : "warning";
  return (
    <>
      <Panel labelledBy="control">
        <h2 id="control">Risk control</h2>
        <StatGrid>
          <Stat label="Risk status" value={status.risk_state} tone={riskTone} />
        </StatGrid>
        <label>
          Reason (recorded) <input value={reason} maxLength={500} onChange={(e) => setReason(e.target.value)} />
        </label>{" "}
        {COMMANDS[status.risk_state].map((command) => (
          <button key={command} disabled={!ready} onClick={() => act(() => post(`/paper/risk/${command}`, { reason }))}>
            {command[0].toUpperCase() + command.slice(1)}
          </button>
        ))}
        {status.risk_state === "HALTED" && <p>A reset moves to RISK_REVIEW. Resuming is a second step.</p>}
        {status.risk_events.length > 0 && (
          <Table head={["When", "Session", "Event", "Change", "By", "Reason"]} caption="Recent risk events">
            {status.risk_events.map((e) => (
              <tr key={e.seq}>
                <td>{e.at.slice(0, 19)}</td>
                <td>{e.session ?? "—"}</td>
                <td>{e.code}</td>
                <td>
                  {e.from_state} → {e.to_state}
                </td>
                <td>{e.actor}</td>
                <td>{e.reason}</td>
              </tr>
            ))}
          </Table>
        )}
      </Panel>

      <Loading state={state}>
        {(book) => (
          <>
            <Panel labelledBy="book">
              <h2 id="book">Portfolio {book.as_of && `at close of ${book.as_of}`}</h2>
              {book.stale && <p role="alert">Some holdings have no current price. New buys are blocked.</p>}
              <StatGrid>
                <Stat label="NAV" value={rupees(book.nav_paise)} />
                <Stat
                  label="Gross exposure"
                  value={percent(book.gross_exposure)}
                  tone={book.gross_exposure * 100 > book.limits.max_gross_pct ? "danger" : "neutral"}
                />
                <Stat
                  label="Drawdown"
                  value={percent(book.drawdown)}
                  tone={book.drawdown * 100 > book.limits.max_drawdown_pct ? "danger" : "neutral"}
                />
                <Stat label="Day" value={percent(book.daily_return)} />
              </StatGrid>
              <dl>
                <dt>Cash / receivable</dt>
                <dd>
                  {rupees(book.cash_paise)} / {rupees(book.receivable_paise)}
                </dd>
                <dt>Limits</dt>
                <dd>
                  gross {book.limits.max_gross_pct}% · drawdown halt {book.limits.max_drawdown_pct}% · day
                  review −{book.limits.max_daily_loss_pct}%
                </dd>
                <dt>Realised / unrealised</dt>
                <dd>
                  {rupees(book.realised_paise)} / {rupees(book.unrealised_paise)}
                </dd>
                <dt>Dividends / charges</dt>
                <dd>
                  {rupees(book.dividends_paise)} / {rupees(book.fees_paise)}
                </dd>
              </dl>
              <Table head={["Name", "Sector", "Shares", "Price", "Value", "Weight", "Unrealised"]}>
                {book.positions.map((p) => (
                  <tr key={p.instrument_id}>
                    <td>{p.instrument_id}</td>
                    <td>{p.sector}</td>
                    <td>{p.shares}</td>
                    <td>{rupees(p.price_paise)}</td>
                    <td>{rupees(p.value_paise)}</td>
                    <td>{percent(p.weight)}</td>
                    <td>{rupees(p.unrealised_paise)}</td>
                  </tr>
                ))}
              </Table>
              <p>
                Concentration by sector (limit {book.limits.max_sector_pct}%, position limit{" "}
                {book.limits.max_position_pct}%):{" "}
                {Object.entries(book.sectors)
                  .map(([sector, weight]) => `${sector} ${percent(weight)}`)
                  .join(" · ") || "nothing held"}
              </p>
            </Panel>
            <Panel labelledBy="orders">
              <h2 id="orders">Pending orders</h2>
              {book.open_orders.length === 0 ? (
                <p>None.</p>
              ) : (
                <Table head={["Name", "Side", "Remaining", "Status", "Decided", "Expires", "Actions"]}>
                  {book.open_orders.map((o) => (
                    <tr key={o.order_id}>
                      <td>{o.instrument_id}</td>
                      <td>{o.side}</td>
                      <td>{o.remaining}</td>
                      <td>{o.status}</td>
                      <td>{o.created_session}</td>
                      <td>{o.expires_session}</td>
                      <td>
                        {o.status === "SUBMITTED" && o.side === "sell" && (
                          <button disabled={busy} onClick={() => act(() => post(`/paper/orders/${o.order_id}/confirm`))}>
                            Confirm exit
                          </button>
                        )}
                        <button
                          disabled={!ready}
                          onClick={() => act(() => post(`/paper/orders/${o.order_id}/cancel`, { reason }))}
                        >
                          Cancel
                        </button>
                      </td>
                    </tr>
                  ))}
                </Table>
              )}
            </Panel>
          </>
        )}
      </Loading>
    </>
  );
}
