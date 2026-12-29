import { get, type Dataset } from "../api";
import { Badge, Loading, Panel, Table, useLoad, useTheme, type Theme } from "../common";

const THEME_LABEL: Record<Theme, string> = { system: "Match system", light: "Light", dark: "Dark" };

export function Settings({ version }: { version: number }) {
  const [theme, setTheme] = useTheme();
  const datasets = useLoad(() => get<Dataset[]>("/datasets"), `settings-datasets:${version}`);
  return (
    <>
      <Panel labelledBy="appearance">
        <h2 id="appearance">Appearance</h2>
        <label>
          Theme{" "}
          <select value={theme} onChange={(e) => setTheme(e.target.value as Theme)}>
            {(Object.keys(THEME_LABEL) as Theme[]).map((t) => (
              <option key={t} value={t}>
                {THEME_LABEL[t]}
              </option>
            ))}
          </select>
        </label>
        <p className="context">Saved in this browser only. "Match system" follows your OS light/dark setting.</p>
      </Panel>

      <Panel labelledBy="datasets">
        <h2 id="datasets">Datasets</h2>
        <Loading state={datasets}>
          {(items) =>
            items.length === 0 ? (
              <p>
                No datasets yet. Datasets are created with the CLI, never uploaded through this page:
                <br />
                <code>edgeloop data generate-synthetic</code> for a synthetic demo dataset, or{" "}
                <code>edgeloop data import &lt;path&gt;</code> for a local file you already have rights to.
              </p>
            ) : (
              <Table head={["Snapshot", "Kind", "Provider", "Rights policy", "As of"]}>
                {items.map((d) => (
                  <tr key={d.id}>
                    <td>
                      <code>{d.id.slice(0, 12)}</code>
                    </td>
                    <td>
                      <Badge tone={d.kind === "SYNTHETIC" ? "positive" : "neutral"}>{d.kind}</Badge>
                    </td>
                    <td>{d.provider_id}</td>
                    <td>
                      <code>{d.rights_policy_id}</code>
                    </td>
                    <td>{d.as_of}</td>
                  </tr>
                ))}
              </Table>
            )
          }
        </Loading>
      </Panel>

      <Panel labelledBy="rights">
        <h2 id="rights">Data rights and imports/exports</h2>
        <p>
          Data rights are deny-by-default. A dataset is usable here only if it was ingested under a rights
          policy that explicitly allows it, and only <code>SYNTHETIC</code> data is generated locally with no
          rights question at all.
        </p>
        <p>
          This page has no file upload, export, or broker-connection control, and none is planned for this
          preview: every dataset and every run is created, imported and inspected from the CLI, and this UI
          only ever reads what the CLI has already produced. There is no live-execution or order-routing
          integration anywhere in EdgeLoop, so there is nothing here to connect to a broker.
        </p>
      </Panel>

      <Panel labelledBy="about">
        <h2 id="about">About this preview</h2>
        <p>
          EdgeLoop v0.1 is a local-first research and paper-trading terminal for Indian cash equities.
          Everything shown is either a synthetic-data simulation or a historical replay; nothing here is
          forward evidence of real-world performance, and nothing here can place a real order.
        </p>
      </Panel>
    </>
  );
}
