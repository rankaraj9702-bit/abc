import React, { useState } from "react";
import { AlertTriangle, Link2, Play, Square, ShieldAlert, Zap, LogOut } from "lucide-react";
import { api, SystemStatus } from "../services/api";

interface Props {
  status: SystemStatus;
  openPositionsCount: number;
  riskEvents: Array<{
    event_type: string;
    severity: string;
    symbol: string | null;
    message: string;
    created_at: string;
  }>;
  onStart: () => Promise<void>;
  onStop: () => Promise<void>;
  onStep: () => Promise<void>;
  onSquareOffAll: () => Promise<void>;
  onEmergencyStop: () => Promise<void>;
  onResetEmergency: () => Promise<void>;
  onResetRiskLock: () => Promise<void>;
  onSwitchMode: (mode: string, confirmLive: boolean, passphrase: string) => Promise<void>;
}

export const SystemStatusPanel: React.FC<Props> = ({
  status,
  openPositionsCount,
  riskEvents,
  onStart,
  onStop,
  onStep,
  onSquareOffAll,
  onEmergencyStop,
  onResetEmergency,
  onResetRiskLock,
  onSwitchMode
}) => {
  const [showLiveModal, setShowLiveModal] = useState(false);
  const [showKiteModal, setShowKiteModal] = useState(false);
  const [requestToken, setRequestToken] = useState("");
  const [kiteMsg, setKiteMsg] = useState("");
  const [brokerAccount, setBrokerAccount] = useState<Record<string, unknown> | null>(null);
  const [passphrase, setPassphrase] = useState("");
  const [ackChecked, setAckChecked] = useState(false);
  const [modeErr, setModeErr] = useState("");

  const openKiteModal = async () => {
    setKiteMsg("");
    setShowKiteModal(true);
    try {
      const acc = await api.getBrokerAccount();
      setBrokerAccount(acc);
    } catch (e) {
      setKiteMsg((e as Error).message);
    }
  };

  const launchZerodhaLogin = async () => {
    setKiteMsg("");
    try {
      const { login_url } = await api.getBrokerLoginUrl();
      window.open(login_url, "_blank", "noopener,noreferrer");
    } catch (e) {
      setKiteMsg((e as Error).message);
    }
  };

  const submitRequestToken = async () => {
    setKiteMsg("");
    try {
      await api.exchangeBrokerToken(requestToken.trim());
      setRequestToken("");
      const acc = await api.getBrokerAccount();
      setBrokerAccount(acc);
      setKiteMsg("Zerodha Kite Connect session authenticated & NSE instruments synced.");
    } catch (e) {
      setKiteMsg((e as Error).message);
    }
  };

  const handleModeClick = async (target: "observation" | "paper" | "live") => {
    setModeErr("");
    if (target === "live") {
      setShowLiveModal(true);
      return;
    }
    try {
      await onSwitchMode(target, false, "");
    } catch (e) {
      setModeErr((e as Error).message);
    }
  };

  const confirmLiveSwitch = async () => {
    setModeErr("");
    try {
      await onSwitchMode("live", ackChecked, passphrase);
      setShowLiveModal(false);
      setPassphrase("");
      setAckChecked(false);
    } catch (e) {
      setModeErr((e as Error).message);
    }
  };

  return (
    <section className="glass-panel rounded-2xl p-5 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <h2 className="text-base font-bold tracking-tight text-white">D. System Status &amp; Command Deck</h2>
            {status.trading_engine_running && (
              <span className="relative flex h-2.5 w-2.5">
                <span className="animate-beacon absolute inline-flex h-full w-full rounded-full bg-emerald-400" />
                <span className="relative inline-flex h-2.5 w-2.5 rounded-full bg-emerald-400" />
              </span>
            )}
          </div>
          <p className="text-xs text-slate-400">
            Feed: <span className="font-mono-num text-slate-300">{status.feed_source}</span> · NSE Hours:{" "}
            <span className={status.nse_market_open ? "font-semibold text-emerald-400" : "text-slate-400"}>
              {status.nse_market_open ? "OPEN (IST)" : "CLOSED (IST)"}
            </span>{" "}
            · Engine State:{" "}
            <span className="font-semibold text-indigo-300">{status.trading_engine_state.toUpperCase()}</span>
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {!status.trading_engine_running ? (
            <button
              onClick={onStart}
              className="inline-flex items-center gap-1.5 rounded-xl bg-gradient-to-r from-emerald-600 to-teal-600 px-3.5 py-2 text-xs font-semibold text-white shadow-lg shadow-emerald-600/25 transition-all duration-200 hover:scale-[1.02] hover:from-emerald-500 hover:to-teal-500 active:scale-[0.98]"
            >
              <Play className="h-3.5 w-3.5" /> Start Engine
            </button>
          ) : (
            <button
              onClick={onStop}
              className="inline-flex items-center gap-1.5 rounded-xl border border-white/15 bg-slate-800/90 px-3.5 py-2 text-xs font-semibold text-white transition-all duration-200 hover:bg-slate-700 active:scale-[0.98]"
            >
              <Square className="h-3.5 w-3.5" /> Pause Engine
            </button>
          )}
          <button
            onClick={openKiteModal}
            className="inline-flex items-center gap-1.5 rounded-xl border border-indigo-400/35 bg-indigo-500/15 px-3.5 py-2 text-xs font-semibold text-indigo-200 transition-all duration-200 hover:border-indigo-400/60 hover:bg-indigo-500/25 active:scale-[0.98]"
          >
            <Link2 className="h-3.5 w-3.5" />{" "}
            {status.kite_api_connected ? "Zerodha Connected" : "Connect Zerodha Demat"}
          </button>
          <button
            onClick={onStep}
            className="inline-flex items-center gap-1.5 rounded-xl border border-white/10 bg-slate-900/80 px-3 py-2 text-xs font-medium text-slate-200 transition-all duration-200 hover:border-white/25 hover:bg-slate-800 active:scale-[0.98]"
          >
            <Zap className="h-3.5 w-3.5 text-sky-400" /> Run 1 Cycle
          </button>
          <button
            onClick={onSquareOffAll}
            disabled={openPositionsCount === 0}
            className="inline-flex items-center gap-1.5 rounded-xl bg-gradient-to-r from-amber-600 to-orange-600 px-3.5 py-2 text-xs font-semibold text-white shadow-lg shadow-amber-600/20 transition-all duration-200 hover:scale-[1.02] hover:from-amber-500 hover:to-orange-500 disabled:cursor-not-allowed disabled:opacity-35 disabled:hover:scale-100"
          >
            <LogOut className="h-3.5 w-3.5" /> Square Off All ({openPositionsCount})
          </button>
          <button
            onClick={onEmergencyStop}
            className="inline-flex items-center gap-1.5 rounded-xl bg-gradient-to-r from-rose-600 to-red-600 px-3.5 py-2 text-xs font-bold text-white shadow-lg shadow-rose-600/25 transition-all duration-200 hover:scale-[1.02] hover:from-rose-500 hover:to-red-500 active:scale-[0.98]"
          >
            <ShieldAlert className="h-3.5 w-3.5" /> EMERGENCY STOP
          </button>
          {status.trading_engine_state === "emergency_stop" && (
            <button
              onClick={onResetEmergency}
              className="rounded-xl border border-amber-500/40 bg-amber-500/15 px-3 py-2 text-xs font-semibold text-amber-300 transition hover:bg-amber-500/25"
            >
              Reset Stop
            </button>
          )}
          {Number(status.risk_status?.consecutive_losses || 0) > 0 &&
            status.trading_engine_state === "paused" && (
              <button
                onClick={onResetRiskLock}
                className="rounded-xl border border-amber-500/40 bg-amber-500/15 px-3 py-2 text-xs font-semibold text-amber-300 transition hover:bg-amber-500/25"
              >
                Reset Risk Lock
              </button>
            )}
        </div>
      </div>

      {status.trading_mode === "live" && (
        <div className="flex items-center gap-2.5 rounded-xl border border-rose-500/50 bg-rose-950/60 px-3.5 py-2.5 text-xs text-rose-200 shadow-inner">
          <AlertTriangle className="h-4 w-4 shrink-0 animate-pulse text-rose-400" />
          <span>
            <strong>LIVE TRADING ACTIVE:</strong> Real capital and Zerodha Kite Connect orders are enabled. All risk
            and cost gates remain enforced.
          </span>
        </div>
      )}

      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4 lg:grid-cols-7">
        <StatusCard
          label="Kite API"
          value={status.kite_api_connected ? "Connected" : "Disconnected"}
          ok={status.kite_api_connected}
          pulse={status.kite_api_connected}
        />
        <StatusCard
          label="Data Feed"
          value={
            status.websocket_connected
              ? "Kite WS"
              : status.feed_source === "ZERODHA_KITE"
                ? "Kite REST"
                : status.feed_source === "NSE_PUBLIC_LIVE"
                  ? "NSE Public Live"
                  : "Simulator"
          }
          ok={
            status.websocket_connected ||
            status.feed_source === "ZERODHA_KITE" ||
            status.feed_source === "NSE_PUBLIC_LIVE" ||
            status.feed_source === "NSE_SIMULATOR_FEED"
          }
          pulse={status.websocket_connected || status.feed_source === "NSE_PUBLIC_LIVE"}
        />
        <StatusCard
          label="Data Freshness"
          value={
            status.market_data_freshness_sec === null
              ? "No ticks"
              : `${status.market_data_freshness_sec}s (${status.engine_cycle_interval_sec ?? 0.01}s loop)`
          }
          ok={!status.market_data_stale}
        />
        <StatusCard
          label="Engine Status"
          value={status.trading_engine_running ? "Running" : "Paused"}
          ok={status.trading_engine_running}
          pulse={status.trading_engine_running}
        />
        <StatusCard
          label="Trading Mode"
          value={status.trading_mode.toUpperCase()}
          ok={status.trading_mode !== "live"}
        />
        <div className="glass-tile rounded-xl p-3">
          <div className="flex items-center justify-between text-[11px] text-slate-400">
            <span>{status.trading_mode === "live" ? "Demat Funds (Live)" : "Available Funds"}</span>
            {status.trading_mode !== "live" && !status.trading_engine_running && (
              <a href="#paper-capital-tab" className="font-medium text-indigo-400 hover:text-indigo-300 hover:underline">
                Edit
              </a>
            )}
          </div>
          <div className="font-mono-num mt-1.5 text-xs font-bold text-emerald-400">
            ₹{status.available_capital.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
          </div>
        </div>
        <StatusCard
          label="Risk Engine"
          value={`${String((status.risk_status?.engine_state as string) || "ok").toUpperCase()} (${Number(
            status.risk_status?.trades_today || 0
          )}/${Number((status.risk_status?.limits as Record<string, number> | undefined)?.max_trades_per_day || 30)})`}
          ok={
            status.trading_engine_state !== "emergency_stop" &&
            status.trading_engine_state !== "locked_out" &&
            Number(status.risk_status?.trades_today || 0) <
              Number((status.risk_status?.limits as Record<string, number> | undefined)?.max_trades_per_day || 30)
          }
        />
      </div>

      {Number(status.risk_status?.trades_today || 0) >=
        Number((status.risk_status?.limits as Record<string, number> | undefined)?.max_trades_per_day || 30) && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-amber-500/45 bg-amber-950/45 px-3.5 py-2.5 text-xs text-amber-200">
          <span>
            <strong>Daily Trade Limit Reached:</strong>{" "}
            {Number(status.risk_status?.trades_today || 0)} /{" "}
            {Number((status.risk_status?.limits as Record<string, number> | undefined)?.max_trades_per_day || 30)} trades
            executed today. No new entries will open until you extend the limit.
          </span>
          <button
            onClick={async () => {
              const limits = (status.risk_status?.limits as Record<string, unknown> | undefined) || {};
              const curMax = Number(limits.max_trades_per_day || 30);
              const curTrades = Number(status.risk_status?.trades_today || 0);
              await api.updateRiskConfig({
                ...limits,
                max_trades_per_day: Math.max(curMax, curTrades) + 50
              });
              await onStep();
            }}
            className="rounded-lg bg-amber-600 px-3 py-1 text-xs font-semibold text-white transition hover:bg-amber-500"
          >
            +50 Trades Limit
          </button>
        </div>
      )}

      <div className="flex flex-wrap items-center gap-2 text-xs">
        <span className="text-slate-400">Trading Mode:</span>
        <div className="inline-flex rounded-xl border border-white/10 bg-slate-950/70 p-1">
          {(["observation", "paper", "live"] as const).map((m) => (
            <button
              key={m}
              onClick={() => handleModeClick(m)}
              className={`rounded-lg px-3 py-1 font-semibold capitalize transition-all duration-200 ${
                status.trading_mode === m
                  ? m === "live"
                    ? "bg-gradient-to-r from-rose-600 to-red-600 text-white shadow-md"
                    : "bg-gradient-to-r from-indigo-600 to-blue-600 text-white shadow-md"
                  : "text-slate-400 hover:text-white"
              }`}
            >
              {m}
            </button>
          ))}
        </div>
        {modeErr && <span className="text-rose-400">{modeErr}</span>}
      </div>

      {riskEvents.length > 0 && (
        <div className="rounded-xl border border-amber-500/30 bg-amber-950/35 px-3.5 py-2 text-xs text-amber-200">
          <strong>Latest Risk Event:</strong> [{riskEvents[0].severity}] {riskEvents[0].message}
        </div>
      )}

      {showKiteModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm">
          <div className="glass-panel animate-fade-up w-full max-w-lg rounded-2xl border border-indigo-500/35 p-5 space-y-4 text-xs">
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-bold text-white">Zerodha Demat &amp; Kite Connect Integration</h3>
              <button onClick={() => setShowKiteModal(false)} className="text-slate-400 hover:text-white">
                Close
              </button>
            </div>

            {!status.kite_configured && (
              <div className="rounded-xl border border-amber-500/40 bg-amber-950/40 p-3 text-amber-200">
                Set your real <code>KITE_API_KEY</code> and <code>KITE_API_SECRET</code> in <code>.env</code> and
                click Reload .env. Set your Kite Developer redirect URL to{" "}
                <code>http://127.0.0.1:8000/api/v1/broker/callback</code>.
              </div>
            )}

            <div className="flex flex-wrap gap-2">
              <button
                onClick={launchZerodhaLogin}
                disabled={!status.kite_configured}
                className="rounded-xl bg-indigo-600 px-3.5 py-2 font-semibold text-white transition hover:bg-indigo-500 disabled:cursor-not-allowed disabled:opacity-40"
              >
                Open Zerodha Kite Login
              </button>
              <button
                onClick={async () => {
                  const res = await api.reloadBrokerConfig();
                  setKiteMsg(
                    res.kite_configured
                      ? "Reloaded .env: Kite API key detected. You can now click Open Zerodha Kite Login."
                      : "Reloaded .env: placeholder credentials still present."
                  );
                }}
                className="rounded-xl border border-white/10 bg-slate-800 px-3.5 py-2 font-semibold text-slate-200 transition hover:bg-slate-700"
              >
                Reload .env
              </button>
              {status.kite_api_connected && (
                <>
                  <button
                    onClick={async () => {
                      const res = await api.syncInstruments();
                      setKiteMsg(`Synced ${String(res.synced_nse_equities)} NSE EQ instruments.`);
                    }}
                    className="rounded-xl bg-slate-800 px-3.5 py-2 font-semibold text-slate-200 transition hover:bg-slate-700"
                  >
                    Sync NSE Instruments
                  </button>
                  <button
                    onClick={async () => {
                      const res = await api.syncDematFunds();
                      setKiteMsg(`Synced Zerodha Demat equity funds: ₹${res.available_equity_margin.toFixed(2)}`);
                    }}
                    className="rounded-xl bg-emerald-700 px-3.5 py-2 font-semibold text-white transition hover:bg-emerald-600"
                  >
                    Sync Demat Funds
                  </button>
                </>
              )}
            </div>

            <div className="space-y-1.5">
              <div className="text-slate-400">Or paste OAuth <code>request_token</code> manually:</div>
              <div className="flex gap-2">
                <input
                  value={requestToken}
                  onChange={(e) => setRequestToken(e.target.value)}
                  placeholder="Paste request_token from Kite redirect"
                  className="flex-1 rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-slate-100"
                />
                <button
                  onClick={submitRequestToken}
                  className="rounded-xl bg-emerald-600 px-4 py-2 font-semibold text-white transition hover:bg-emerald-500"
                >
                  Connect
                </button>
              </div>
            </div>

            {kiteMsg && <div className="text-emerald-300">{kiteMsg}</div>}

            {brokerAccount && Boolean(brokerAccount.connected) && (
              <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-3 space-y-1">
                <div>
                  Account: <strong>{String(brokerAccount.user_name || brokerAccount.user_id)}</strong> (
                  {String(brokerAccount.user_id)})
                </div>
                <div>
                  Available Equity Margin:{" "}
                  <strong className="font-mono-num text-emerald-400">
                    ₹{Number(brokerAccount.available_equity_margin || 0).toFixed(2)}
                  </strong>
                </div>
                <div>
                  Demat Holdings: <strong>{((brokerAccount.holdings as unknown[]) || []).length}</strong> · Synced NSE
                  Instruments: <strong>{String(brokerAccount.synced_instruments || 0)}</strong>
                </div>
              </div>
            )}
          </div>
        </div>
      )}

      {showLiveModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm">
          <div className="glass-panel animate-fade-up w-full max-w-md rounded-2xl border border-rose-500/40 p-5 space-y-4">
            <div className="flex items-center gap-2 text-rose-400">
              <AlertTriangle className="h-5 w-5" />
              <h3 className="text-sm font-bold uppercase">Live Trading Authorization Warning</h3>
            </div>
            <p className="text-xs text-slate-300">
              Activating LIVE TRADING will route real MIS equity orders to Zerodha Kite Connect using real capital.
              Ensure you have completed extended paper trading and verified your risk limits.
            </p>
            <label className="flex items-start gap-2 text-xs text-slate-200">
              <input
                type="checkbox"
                checked={ackChecked}
                onChange={(e) => setAckChecked(e.target.checked)}
                className="mt-0.5"
              />
              <span>I explicitly authorize live order placement and accept full financial responsibility.</span>
            </label>
            <input
              type="password"
              value={passphrase}
              onChange={(e) => setPassphrase(e.target.value)}
              placeholder="Enter LIVE_TRADING_AUTH_PASSPHRASE"
              className="w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-slate-100"
            />
            {modeErr && <div className="text-xs text-rose-400">{modeErr}</div>}
            <div className="flex justify-end gap-2">
              <button
                onClick={() => setShowLiveModal(false)}
                className="rounded-xl bg-slate-800 px-3.5 py-2 text-xs text-slate-300 hover:bg-slate-700"
              >
                Cancel
              </button>
              <button
                onClick={confirmLiveSwitch}
                className="rounded-xl bg-rose-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-rose-500"
              >
                Authorize LIVE Mode
              </button>
            </div>
          </div>
        </div>
      )}
    </section>
  );
};

const StatusCard: React.FC<{ label: string; value: string; ok: boolean; pulse?: boolean }> = ({
  label,
  value,
  ok,
  pulse
}) => (
  <div className="glass-tile rounded-xl p-3">
    <div className="flex items-center justify-between text-[11px] text-slate-400">
      <span>{label}</span>
      {pulse && (
        <span className="relative flex h-2 w-2">
          <span className="animate-beacon absolute inline-flex h-full w-full rounded-full bg-emerald-400" />
          <span className="relative inline-flex h-2 w-2 rounded-full bg-emerald-400" />
        </span>
      )}
    </div>
    <div className={`font-mono-num mt-1.5 text-xs font-bold ${ok ? "text-emerald-400" : "text-amber-400"}`}>
      {value}
    </div>
  </div>
);
