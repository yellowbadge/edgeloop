export type DataKind = "SYNTHETIC" | "IMPORTED";

export type Dataset = {
  id: string;
  kind: DataKind;
  provider_id: string;
  rights_policy_id: string;
  as_of: string;
  row_counts: Record<string, number>;
  warning_counts: Record<string, number>;
};

export type ResearchRun = {
  id: string;
  strategy_id: string;
  data_kind: DataKind;
  result_hash: string;
  summary: { sessions: number; end_nav_paise: number; start_nav_paise: number; max_drawdown: number };
};

export type Job = { job_id: string; status: string; requested: number; completed: number; message: string };

export type PaperRun = {
  id: string;
  mode: "PAPER";
  data_kind: DataKind;
  dataset_snapshot_id: string;
  strategy_id: string;
  policy_id: string;
  last_session: string | null;
  dataset_as_of: string;
  steps: number;
  total_steps: number;
  nav_paise: number;
  cash_paise: number;
  drawdown: number;
  latest_job: Job | null;
};

export type RiskEvent = {
  seq: number;
  session: string | null;
  from_state: string;
  to_state: string;
  code: string;
  actor: string;
  reason: string;
  at: string;
};
export type RiskState = "RUNNING" | "PAUSED" | "RISK_REVIEW" | "HALTED";
export type Status = { risk_state: RiskState; risk_events: RiskEvent[] };

export type Decision = {
  decision_id: string;
  instrument_id: string;
  session: string;
  action: string;
  reason_code: string;
  rank: number | null;
  current_shares: number;
  target_shares: number;
  requested: number;
  approved: number;
  risk_outcome: string;
  risk_codes: string[];
  order_status: string | null;
  detail: Record<string, number | string | boolean | null>;
};
export type Scout = { session: string | null; sessions: string[]; items: Decision[] };

export type Order = {
  order_id: string;
  instrument_id: string;
  side: "buy" | "sell";
  quantity: number;
  remaining: number;
  status: string;
  created_session: string;
  expires_session: string;
};

export type Portfolio = {
  as_of: string | null;
  nav_paise: number;
  cash_paise: number;
  receivable_paise: number;
  gross_exposure: number;
  drawdown: number;
  daily_return: number | null;
  stale: boolean;
  realised_paise: number;
  unrealised_paise: number;
  dividends_paise: number;
  fees_paise: number;
  positions: {
    instrument_id: string;
    sector: string;
    shares: number;
    price_paise: number;
    value_paise: number;
    weight: number;
    unrealised_paise: number;
  }[];
  sectors: Record<string, number>;
  open_orders: Order[];
  limits: Record<string, number>;
  policy_id: string;
  history: { session: string; nav_paise: number; drawdown: number }[];
};

export type Journal = { total: number; items: Decision[] };

export type ModelVersion = {
  id: string;
  kind: string;
  dataset_snapshot_id: string;
  feature_manifest_hash: string;
  split_hash: string;
  config_json: Record<string, unknown>;
  config_hash: string;
  source_revision: string;
  artifact_format: string;
  artifact_hash: string;
  metrics_json: Record<string, unknown>;
  metrics_hash: string;
  created_at: string;
};

export type Finding = {
  id: string;
  paper_run_id: string;
  as_of: string;
  category: string;
  decision_ids: string[];
  sample_count: number;
  observation: string;
  pattern: string | null;
  uncertainty: string;
  created_at: string;
};

export type Trial = {
  trial_id: string;
  generation_id: string;
  status: string;
  hypothesis: {
    weakness: string;
    evidence: string;
    field: string;
    old_value: number;
    new_value: number;
    expected_improvement: string;
    risks: string;
    experiment_criteria: string;
  } | null;
  finding_ids: string[] | null;
  champion_config_hash: string | null;
  challenger_config_hash: string | null;
  window_start: string | null;
  window_end: string | null;
  metrics: Record<string, unknown> | null;
  failed_gates: string[] | null;
  registered_at: string;
  decided_at: string | null;
  reviewed_by: string | null;
  review_note: string | null;
};

export type ShadowSummary = {
  shadow_run_id: string;
  trial_id: string;
  label: string;
  challenger_config_hash: string;
  dataset_snapshot_id: string;
  window_start_session: string;
  closed: boolean;
  created_at: string;
};

export type ShadowStep = {
  session: string;
  champion_nav_paise: number;
  challenger_nav_paise: number;
  champion_risk_state: string;
  challenger_risk_state: string;
};

export type ShadowRun = {
  shadow_run_id: string;
  trial_id: string;
  label: string;
  champion_config_hash: string;
  challenger_config_hash: string;
  gates_hash: string;
  dataset_snapshot_id: string;
  window_start_session: string;
  code_hash: string;
  validation_manifest_hash: string;
  closed: boolean;
  close_reason: string | null;
  steps: ShadowStep[];
  champion_weekly_reviews: number;
  challenger_weekly_reviews: number;
  champion_matured_decisions: number;
  challenger_matured_decisions: number;
  champion_max_drawdown_pct: number;
  challenger_max_drawdown_pct: number;
  champion_turnover_ratio: number;
  challenger_turnover_ratio: number;
};

export type Trace = {
  decision: Decision;
  run: Record<string, string>;
  events: {
    order_id: string;
    session: string;
    status: string;
    remaining: number;
    filled: number;
    price_paise: number | null;
    reason: string;
    actor: string;
  }[];
  ledger: {
    sequence: number;
    session: string;
    event_type: string;
    shares_delta: number;
    cash_delta_paise: number;
  }[];
  outcome: { available_at: string; forward_return: number } | null;
};

export type PromotionEvent = {
  promotion_id: string;
  event: "approved" | "rolled_back";
  shadow_run_id: string;
  trial_id: string;
  prior_champion_config_hash: string | null;
  new_champion_config_hash: string | null;
  policy_hash: string | null;
  gates_hash: string | null;
  dataset_snapshot_id: string | null;
  validation_manifest_hash: string | null;
  reviewed_by: string;
  note: string | null;
  at: string;
};

export type Champion = { config_hash: string | null; resolvable: boolean; detail: string | null };

export type Eligibility = {
  eligible: boolean;
  reason: string | null;
  reproduced: boolean | null;
  reproducibility_reasons: string[];
};

/** The session token arrives once in the URL fragment; keep it for this tab only. */
export function takeToken(): string {
  const found = window.location.hash.match(/token=([^&]+)/)?.[1];
  if (found) {
    sessionStorage.setItem("edgeloop-token", found);
    window.history.replaceState(null, "", window.location.pathname);
  }
  return found ?? sessionStorage.getItem("edgeloop-token") ?? "";
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const headers: Record<string, string> = { "x-edgeloop-token": takeToken() };
  if (init?.body !== undefined) headers["content-type"] = "application/json";
  const response = await fetch(`/api/v1${path}`, { ...init, headers });
  if (response.status === 401) {
    throw new Error("No valid session. Open the address printed by `edgeloop start`.");
  }
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    throw new Error(body?.message ?? `Request failed (${response.status})`);
  }
  return response.json() as Promise<T>;
}

export const get = <T>(path: string) => request<T>(path);
export const post = <T>(path: string, body?: unknown) =>
  request<T>(path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) });
