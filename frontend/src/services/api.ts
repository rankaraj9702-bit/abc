export interface ScannerRow {
  symbol: string;
  ltp: number;
  day_change_pct?: number;
  mover_tag?: string;
  best_bid: number;
  best_ask: number;
  spread: number;
  spread_pct: number;
  volume: number;
  relative_volume: number;
  market_cap_cr: number;
  liquidity_score: number;
  composite_rank_score: number;
  strategy_signal: string;
  confidence: number;
  obi: number;
  estimated_net_profit: number;
  total_estimated_cost: number;
  eligibility: string;
  passed_filters: boolean;
  rejection_reasons: string[];
}

export interface OpenPosition {
  position_id: string;
  symbol: string;
  side: string;
  quantity: number;
  entry_price: number;
  current_price: number;
  gross_pnl: number;
  entry_charges: number;
  estimated_exit_costs: number;
  net_pnl: number;
  stop_loss: number;
  target_price: number;
  trailing_stop: number;
  holding_duration_sec: number;
}

export interface ClosedTrade {
  transaction_id: string;
  symbol: string;
  side: string;
  quantity: number;
  entry_price: number;
  exit_price: number;
  gross_pnl: number;
  total_charges: number;
  net_pnl: number;
  net_return_pct: number;
  exit_reason: string;
  closed_at: string;
}

export interface AnalyticsSummary {
  starting_capital: number;
  available_capital: number;
  capital_deployed: number;
  daily_pnl: number;
  realized_net_pnl: number;
  unrealized_net_pnl: number;
  total_gross_pnl: number;
  total_brokerage_and_taxes: number;
  stcg_tax_rate_pct: number;
  estimated_stcg_tax: number;
  actual_post_tax_profit: number;
  charges_drag_pct: number;
  total_trades: number;
  winning_trades: number;
  losing_trades: number;
  win_rate_pct: number;
  avg_profit_per_trade: number;
  avg_loss_per_trade: number;
  profit_factor: number;
  max_drawdown_pct: number;
  return_on_capital_pct: number;
  sharpe_ratio: number;
  equity_curve: number[];
}

export interface SystemStatus {
  kite_api_connected: boolean;
  kite_configured: boolean;
  websocket_connected: boolean;
  feed_source: string;
  nse_market_open?: boolean;
  market_data_freshness_sec: number | null;
  market_data_stale: boolean;
  engine_cycle_interval_sec?: number;
  market_data_stale_sec?: number;
  trading_engine_running: boolean;
  trading_engine_state: string;
  trading_mode: "observation" | "paper" | "live";
  available_capital: number;
  demat_available_funds?: number | null;
  risk_status: Record<string, unknown>;
}

export interface ScannerSummary {
  total_scanned: number;
  passed_filters: number;
  selected_count: number;
  eligible_signals: number;
}

export interface DashboardSnapshot {
  timestamp: string;
  system_status: SystemStatus;
  scanner_summary?: ScannerSummary;
  scanner_config?: Record<string, number>;
  scanner: ScannerRow[];
  open_positions: OpenPosition[];
  closed_trades: ClosedTrade[];
  analytics: AnalyticsSummary;
  risk_events: Array<{
    event_type: string;
    severity: string;
    symbol: string | null;
    message: string;
    created_at: string;
  }>;
  fee_schedule: Record<string, string | number>;
}

const API_BASE = "/api/v1";

async function request<T>(path: string, options?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    headers: { "Content-Type": "application/json" },
    ...options
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    const detail = err?.detail;
    const msg = Array.isArray(detail)
      ? detail.map((d: { loc?: unknown[]; msg?: string }) => `${(d.loc || []).slice(1).join(".")}: ${d.msg || "Invalid value"}`).join("; ")
      : typeof detail === "string"
      ? detail
      : res.statusText || "API Request Failed";
    throw new Error(msg);
  }
  return res.json() as Promise<T>;
}

export const api = {
  getDashboard: () => request<DashboardSnapshot>("/dashboard"),
  startEngine: () => request<{ started: boolean }>("/engine/start", { method: "POST" }),
  stopEngine: () => request<{ stopped: boolean }>("/engine/stop", { method: "POST" }),
  stepEngine: () => request<DashboardSnapshot>("/engine/step", { method: "POST" }),
  emergencyStop: (reason: string) =>
    request<{ emergency_stopped: boolean; positions_closed: number }>("/engine/emergency-stop", {
      method: "POST",
      body: JSON.stringify({ reason })
    }),
  squareOffAll: () =>
    request<{ squared_off: boolean; positions_closed: number; closed_symbols: string[] }>("/engine/square-off", {
      method: "POST"
    }),
  resetEmergencyStop: () => request<{ reset: boolean }>("/engine/emergency-reset", { method: "POST" }),
  resetRiskLock: () => request<{ reset: boolean }>("/engine/risk-reset", { method: "POST" }),
  reloadBrokerConfig: () =>
    request<{ kite_configured: boolean; kite_connected: boolean }>("/broker/reload-config", { method: "POST" }),
  switchMode: (mode: string, confirmLive: boolean, passphrase: string) =>
    request<{ mode: string }>("/engine/mode", {
      method: "POST",
      body: JSON.stringify({
        mode,
        confirm_live_acknowledgement: confirmLive,
        passphrase
      })
    }),
  getConfig: () => request<Record<string, Record<string, unknown>>>("/config"),
  queryScannerAll: (q: string, status: string, limit = 100, offset = 0) =>
    request<{ total: number; offset: number; limit: number; rows: ScannerRow[] }>(
      `/scanner/all?q=${encodeURIComponent(q)}&status=${encodeURIComponent(status)}&limit=${limit}&offset=${offset}`
    ),
  updateScannerConfig: (cfg: Record<string, unknown>) =>
    request("/config/scanner", { method: "PUT", body: JSON.stringify(cfg) }),
  updateRiskConfig: (cfg: Record<string, unknown>) =>
    request("/config/risk", { method: "PUT", body: JSON.stringify(cfg) }),
  updateFeeConfig: (cfg: Record<string, unknown>) =>
    request("/config/fees", { method: "PUT", body: JSON.stringify(cfg) }),
  previewFees: (payload: Record<string, unknown>) =>
    request<Record<string, unknown>>("/fees/preview", {
      method: "POST",
      body: JSON.stringify(payload)
    }),
  runBacktest: (payload: Record<string, unknown>) =>
    request<Record<string, unknown>>("/backtest/run", {
      method: "POST",
      body: JSON.stringify(payload)
    }),
  getBrokerLoginUrl: () => request<{ login_url: string }>("/broker/login-url"),
  exchangeBrokerToken: (requestToken: string) =>
    request<Record<string, unknown>>("/broker/session", {
      method: "POST",
      body: JSON.stringify({ request_token: requestToken })
    }),
  getBrokerAccount: () => request<Record<string, unknown>>("/broker/account"),
  syncInstruments: () => request<Record<string, unknown>>("/broker/sync-instruments", { method: "POST" }),
  syncDematFunds: () => request<{ available_equity_margin: number }>("/broker/sync-funds", { method: "POST" }),
  reconcileBroker: () =>
    request<{ reconciled: boolean; mismatches: Array<Record<string, unknown>> }>("/broker/reconcile", {
      method: "POST"
    }),
  updatePaperCapital: (payload: {
    starting_capital: number;
    max_capital_deployed?: number;
    max_capital_per_trade?: number;
    max_concurrent_positions?: number;
    max_trades_per_day?: number;
    reset_session: boolean;
  }) =>
    request<Record<string, number>>("/portfolio/paper-capital", {
      method: "PUT",
      body: JSON.stringify(payload)
    })
};

export function connectDashboardSocket(onMessage: (snap: DashboardSnapshot) => void): WebSocket {
  const proto = window.location.protocol === "https:" ? "wss" : "ws";
  const ws = new WebSocket(`${proto}://${window.location.host}/api/v1/ws/dashboard`);
  ws.onmessage = (evt) => {
    try {
      onMessage(JSON.parse(evt.data) as DashboardSnapshot);
    } catch {
      // ignore malformed frames
    }
  };
  return ws;
}
