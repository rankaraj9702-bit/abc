import React, { useEffect, useRef, useState } from "react";
import { Calculator, Coins, FlaskConical } from "lucide-react";
import { api, SystemStatus } from "../services/api";

interface Props {
  status: SystemStatus;
  openPositionsCount?: number;
  onUpdated: () => Promise<void>;
}

export const ConfigAndFeeLab: React.FC<Props> = ({ status, openPositionsCount = 0, onUpdated }) => {
  const [activeTab, setActiveTab] = useState<"paper_capital" | "fees" | "backtest">("paper_capital");

  // Paper capital editor state
  const [paperAmount, setPaperAmount] = useState<number>(status.available_capital || 100000);
  const [maxDeployed, setMaxDeployed] = useState<number>(80000);
  const [maxPerTrade, setMaxPerTrade] = useState<number>(20000);
  const [maxPositions, setMaxPositions] = useState<number>(4);
  const [maxTradesPerDay, setMaxTradesPerDay] = useState<number>(100);
  const [resetSession, setResetSession] = useState<boolean>(true);
  const [capMsg, setCapMsg] = useState<string>("");
  const [capErr, setCapErr] = useState<string>("");
  const lastSyncedLimitsRef = useRef<string>("");

  // Fee simulator state
  const [symbol, setSymbol] = useState("TATASTEEL");
  const [qty, setQty] = useState(100);
  const [entryPrice, setEntryPrice] = useState(150.0);
  const [exitPrice, setExitPrice] = useState(150.75);
  const [feeResult, setFeeResult] = useState<Record<string, unknown> | null>(null);

  // Backtester state
  const [btResult, setBtResult] = useState<Record<string, unknown> | null>(null);
  const [loadingBt, setLoadingBt] = useState(false);

  useEffect(() => {
    const limits = (status.risk_status?.limits as Record<string, number> | undefined) || {};
    const key = JSON.stringify([
      limits.starting_capital,
      limits.max_capital_deployed,
      limits.max_capital_per_trade,
      limits.max_concurrent_positions,
      limits.max_trades_per_day
    ]);
    // Only sync inputs when backend limits actually change (never clobber user edits on 0.25s WS ticks)
    if (key === lastSyncedLimitsRef.current) return;
    lastSyncedLimitsRef.current = key;
    if (limits.starting_capital) setPaperAmount(limits.starting_capital);
    if (limits.max_capital_deployed) setMaxDeployed(limits.max_capital_deployed);
    if (limits.max_capital_per_trade) setMaxPerTrade(limits.max_capital_per_trade);
    if (limits.max_concurrent_positions) setMaxPositions(limits.max_concurrent_positions);
    if (limits.max_trades_per_day) setMaxTradesPerDay(limits.max_trades_per_day);
  }, [status.risk_status]);

  const applyPreset = (amount: number) => {
    setPaperAmount(amount);
    setMaxDeployed(Math.round(amount * 0.8));
    setMaxPerTrade(Math.round(amount * 0.25));
  };

  const savePaperCapital = async (forceResetWithSquareOff = false) => {
    setCapMsg("");
    setCapErr("");
    try {
      if (forceResetWithSquareOff) {
        if (status.trading_engine_running) {
          await api.stopEngine();
        }
        if (openPositionsCount > 0) {
          await api.squareOffAll();
        }
      }
      const res = await api.updatePaperCapital({
        starting_capital: paperAmount,
        max_capital_deployed: maxDeployed,
        max_capital_per_trade: maxPerTrade,
        max_concurrent_positions: maxPositions,
        max_trades_per_day: maxTradesPerDay,
        reset_session: forceResetWithSquareOff ? true : resetSession
      });
      await onUpdated();
      setCapMsg(
        `Updated paper funds to ₹${Number(res.available_capital).toFixed(2)} (Starting: ₹${Number(
          res.starting_capital
        ).toFixed(2)}, Max Deployed: ₹${Number(res.max_capital_deployed).toFixed(2)}, Max/Trade: ₹${Number(
          res.max_capital_per_trade
        ).toFixed(2)}, Max Positions: ${res.max_concurrent_positions}, Max Trades/Day: ${res.max_trades_per_day}).`
      );
    } catch (e) {
      setCapErr((e as Error).message);
    }
  };

  const runFeePreview = async () => {
    const res = await api.previewFees({
      symbol,
      side: "BUY",
      product: "MIS",
      quantity: qty,
      entry_price: entryPrice,
      exit_price: exitPrice
    });
    setFeeResult(res);
  };

  const runBacktest = async () => {
    setLoadingBt(true);
    try {
      const res = await api.runBacktest({});
      setBtResult(res);
    } finally {
      setLoadingBt(false);
    }
  };

  const btSummary = btResult?.summary as Record<string, number> | undefined;
  const btSens = (btResult?.slippage_sensitivity as Array<Record<string, number>>) || [];
  const editDisabled = status.trading_mode === "live";
  const needsStopForReset = status.trading_engine_running || openPositionsCount > 0;

  return (
    <section id="paper-capital-tab" className="glass-panel rounded-2xl p-5 space-y-4">
      <div className="inline-flex flex-wrap items-center gap-1.5 rounded-xl border border-white/10 bg-slate-950/75 p-1 text-xs">
        <button
          onClick={() => setActiveTab("paper_capital")}
          className={`inline-flex items-center gap-1.5 rounded-lg px-3.5 py-2 font-semibold transition-all duration-200 ${
            activeTab === "paper_capital"
              ? "bg-gradient-to-r from-indigo-600 to-blue-600 text-white shadow-md"
              : "text-slate-400 hover:text-white"
          }`}
        >
          <Coins className="h-3.5 w-3.5" /> Edit Paper Funds &amp; Capital
        </button>
        <button
          onClick={() => setActiveTab("fees")}
          className={`inline-flex items-center gap-1.5 rounded-lg px-3.5 py-2 font-semibold transition-all duration-200 ${
            activeTab === "fees"
              ? "bg-gradient-to-r from-indigo-600 to-blue-600 text-white shadow-md"
              : "text-slate-400 hover:text-white"
          }`}
        >
          <Calculator className="h-3.5 w-3.5" /> Fee &amp; Net Profitability Simulator
        </button>
        <button
          onClick={() => setActiveTab("backtest")}
          className={`inline-flex items-center gap-1.5 rounded-lg px-3.5 py-2 font-semibold transition-all duration-200 ${
            activeTab === "backtest"
              ? "bg-gradient-to-r from-indigo-600 to-blue-600 text-white shadow-md"
              : "text-slate-400 hover:text-white"
          }`}
        >
          <FlaskConical className="h-3.5 w-3.5" /> Bias-Free Backtester
        </button>
      </div>

      {activeTab === "paper_capital" && (
        <div className="animate-fade-up space-y-4 text-xs">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-base font-bold text-white">Paper Trading Available Amount</h2>
              <p className="text-xs text-slate-400">
                Set your virtual capital before starting Paper Trading. Live mode automatically uses your Zerodha Demat
                equity funds.
              </p>
            </div>
            <div className="flex flex-wrap gap-1.5">
              {[10000, 25000, 50000, 100000, 250000, 500000, 1000000, 5000000, 10000000].map((amt) => (
                <button
                  key={amt}
                  type="button"
                  disabled={editDisabled}
                  onClick={() => applyPreset(amt)}
                  className="font-mono-num rounded-lg border border-white/10 bg-slate-900/90 px-2.5 py-1 text-[11px] text-slate-200 transition hover:border-indigo-400/50 hover:bg-indigo-500/15 disabled:opacity-40"
                >
                  ₹{amt.toLocaleString("en-IN")}
                </button>
              ))}
            </div>
          </div>

          {(editDisabled || needsStopForReset) && (
            <div className="rounded-xl border border-amber-500/40 bg-amber-950/40 px-3.5 py-2.5 text-amber-200">
              {status.trading_mode === "live"
                ? "LIVE mode is active: trading capital is automatically synced from your Zerodha Demat account."
                : "Engine is active or positions are open: uncheck 'Reset paper trade history' to increase capital live, or click 'Pause, Square Off & Reset'."}
            </div>
          )}

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-5">
            <label className="space-y-1">
              <span className="text-slate-400">Available Paper Capital (₹)</span>
              <input
                type="number"
                min={500}
                step={500}
                disabled={editDisabled}
                value={paperAmount}
                onChange={(e) => setPaperAmount(Number(e.target.value))}
                className="font-mono-num w-full rounded-xl border border-slate-700/80 bg-slate-950 px-3 py-2 text-slate-100 focus:border-indigo-400 focus:outline-none disabled:opacity-50"
              />
            </label>
            <label className="space-y-1">
              <span className="text-slate-400">Max Capital Deployed (₹)</span>
              <input
                type="number"
                min={500}
                step={500}
                disabled={editDisabled}
                value={maxDeployed}
                onChange={(e) => setMaxDeployed(Number(e.target.value))}
                className="font-mono-num w-full rounded-xl border border-slate-700/80 bg-slate-950 px-3 py-2 text-slate-100 focus:border-indigo-400 focus:outline-none disabled:opacity-50"
              />
            </label>
            <label className="space-y-1">
              <span className="text-slate-400">Max Capital Per Trade (₹)</span>
              <input
                type="number"
                min={500}
                step={500}
                disabled={editDisabled}
                value={maxPerTrade}
                onChange={(e) => setMaxPerTrade(Number(e.target.value))}
                className="font-mono-num w-full rounded-xl border border-slate-700/80 bg-slate-950 px-3 py-2 text-slate-100 focus:border-indigo-400 focus:outline-none disabled:opacity-50"
              />
            </label>
            <label className="space-y-1">
              <span className="text-slate-400">Max Concurrent Trades</span>
              <input
                type="number"
                min={1}
                max={50}
                step={1}
                disabled={editDisabled}
                value={maxPositions}
                onChange={(e) => setMaxPositions(Number(e.target.value))}
                className="font-mono-num w-full rounded-xl border border-slate-700/80 bg-slate-950 px-3 py-2 text-slate-100 focus:border-indigo-400 focus:outline-none disabled:opacity-50"
              />
            </label>
            <label className="space-y-1">
              <span className="text-slate-400">Max Trades / Day</span>
              <input
                type="number"
                min={1}
                max={2000}
                step={10}
                disabled={editDisabled}
                value={maxTradesPerDay}
                onChange={(e) => setMaxTradesPerDay(Number(e.target.value))}
                className="font-mono-num w-full rounded-xl border border-slate-700/80 bg-slate-950 px-3 py-2 text-slate-100 focus:border-indigo-400 focus:outline-none disabled:opacity-50"
              />
            </label>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3">
            <label className="flex items-center gap-2 text-slate-300">
              <input
                type="checkbox"
                disabled={editDisabled}
                checked={resetSession}
                onChange={(e) => setResetSession(e.target.checked)}
              />
              <span>Reset paper trade history &amp; equity curve</span>
            </label>
            <div className="flex flex-wrap items-center gap-2">
              {needsStopForReset && !editDisabled && (
                <button
                  type="button"
                  onClick={() => savePaperCapital(true)}
                  className="rounded-xl border border-amber-400/40 bg-amber-500/15 px-4 py-2 font-semibold text-amber-200 transition hover:bg-amber-500/25"
                >
                  Pause, Square Off &amp; Reset
                </button>
              )}
              <button
                onClick={() => savePaperCapital(false)}
                disabled={editDisabled}
                className="rounded-xl bg-gradient-to-r from-emerald-600 to-teal-600 px-5 py-2 font-semibold text-white shadow-lg shadow-emerald-600/20 transition-all duration-200 hover:scale-[1.02] hover:from-emerald-500 hover:to-teal-500 disabled:cursor-not-allowed disabled:opacity-40"
              >
                Apply Paper Capital
              </button>
            </div>
          </div>

          {capMsg && <div className="text-emerald-400">{capMsg}</div>}
          {capErr && <div className="text-rose-400">{capErr}</div>}
        </div>
      )}

      {activeTab === "fees" && (
        <div className="animate-fade-up space-y-4">
          <h2 className="text-base font-bold text-white">Net Profitability &amp; Zerodha Cost Simulator</h2>
          <div className="grid grid-cols-2 gap-3 text-xs sm:grid-cols-4">
            <label className="space-y-1">
              <span className="text-slate-400">Symbol</span>
              <input
                value={symbol}
                onChange={(e) => setSymbol(e.target.value)}
                className="w-full rounded-xl border border-slate-700/80 bg-slate-950 px-3 py-2 text-slate-100"
              />
            </label>
            <label className="space-y-1">
              <span className="text-slate-400">Qty</span>
              <input
                type="number"
                value={qty}
                onChange={(e) => setQty(Number(e.target.value))}
                className="font-mono-num w-full rounded-xl border border-slate-700/80 bg-slate-950 px-3 py-2 text-slate-100"
              />
            </label>
            <label className="space-y-1">
              <span className="text-slate-400">Entry (₹)</span>
              <input
                type="number"
                step="0.05"
                value={entryPrice}
                onChange={(e) => setEntryPrice(Number(e.target.value))}
                className="font-mono-num w-full rounded-xl border border-slate-700/80 bg-slate-950 px-3 py-2 text-slate-100"
              />
            </label>
            <label className="space-y-1">
              <span className="text-slate-400">Target Exit (₹)</span>
              <input
                type="number"
                step="0.05"
                value={exitPrice}
                onChange={(e) => setExitPrice(Number(e.target.value))}
                className="font-mono-num w-full rounded-xl border border-slate-700/80 bg-slate-950 px-3 py-2 text-slate-100"
              />
            </label>
          </div>
          <button
            onClick={runFeePreview}
            className="rounded-xl bg-gradient-to-r from-indigo-600 to-blue-600 px-4 py-2 text-xs font-semibold text-white shadow-md shadow-indigo-600/20 transition hover:from-indigo-500 hover:to-blue-500"
          >
            Calculate Zerodha Charges &amp; Net Eligibility
          </button>

          {feeResult && (
            <div className="rounded-xl border border-white/10 bg-slate-950/75 p-4 text-xs space-y-2">
              <div className="flex justify-between">
                <span className="text-slate-400">Gross Profit:</span>
                <span className="font-mono-num font-semibold">₹{Number(feeResult.gross_profit).toFixed(2)}</span>
              </div>
              <div className="flex justify-between">
                <span className="text-slate-400">Brokerage / STT / NSE / SEBI / Stamp / GST:</span>
                <span className="font-mono-num text-amber-300">
                  ₹{Number(feeResult.brokerage).toFixed(2)} / ₹{Number(feeResult.stt).toFixed(2)} / ₹
                  {Number(feeResult.exchange_charges).toFixed(2)} / ₹{Number(feeResult.sebi_charges).toFixed(2)} / ₹
                  {Number(feeResult.stamp_duty).toFixed(2)} / ₹{Number(feeResult.gst).toFixed(2)}
                </span>
              </div>
              <div className="flex justify-between">
                <span className="text-slate-400">Spread + Slippage Cost:</span>
                <span className="font-mono-num text-amber-300">
                  ₹{(Number(feeResult.spread_cost) + Number(feeResult.slippage_cost)).toFixed(2)}
                </span>
              </div>
              <div className="flex justify-between border-t border-white/10 pt-2 font-semibold">
                <span>Estimated Net Profit (Pre-ITR):</span>
                <span
                  className={`font-mono-num ${
                    Number(feeResult.estimated_net_profit) > 0 ? "text-emerald-400" : "text-rose-400"
                  }`}
                >
                  ₹{Number(feeResult.estimated_net_profit).toFixed(2)} (
                  {Number(feeResult.expected_net_return_pct).toFixed(3)}%)
                </span>
              </div>
              <div className="flex justify-between">
                <span className="text-slate-400">Est. 20% STCG Tax / Actual Post-Tax Profit:</span>
                <span className="font-mono-num text-emerald-300">
                  Tax ₹{Number(feeResult.estimated_stcg_tax || 0).toFixed(2)} → Take-Home ₹
                  {Number(feeResult.post_tax_net_profit || 0).toFixed(2)}
                </span>
              </div>
              <div className="pt-1">
                Eligibility:{" "}
                <span
                  className={`rounded-md px-2 py-0.5 font-semibold ${
                    feeResult.eligible ? "bg-emerald-500/20 text-emerald-300" : "bg-rose-500/20 text-rose-300"
                  }`}
                >
                  {feeResult.eligible
                    ? "ELIGIBLE"
                    : `REJECTED (${(feeResult.rejection_reasons as string[]).join("; ")})`}
                </span>
              </div>
            </div>
          )}
        </div>
      )}

      {activeTab === "backtest" && (
        <div className="animate-fade-up space-y-4">
          <div className="flex items-center justify-between">
            <div>
              <h2 className="text-base font-bold text-white">Bias-Free Backtesting Engine</h2>
              <p className="text-xs text-slate-400">T+1 conservative fills, full Zerodha fees, slippage sensitivity</p>
            </div>
            <button
              onClick={runBacktest}
              disabled={loadingBt}
              className="rounded-xl bg-gradient-to-r from-emerald-600 to-teal-600 px-4 py-2 text-xs font-semibold text-white shadow-md shadow-emerald-600/20 transition hover:from-emerald-500 hover:to-teal-500 disabled:opacity-50"
            >
              {loadingBt ? "Running..." : "Run Backtest"}
            </button>
          </div>

          {btSummary && (
            <div className="space-y-3 text-xs">
              <div className="grid grid-cols-3 gap-3">
                <div className="glass-tile rounded-xl p-3">
                  <div className="text-slate-400">Trades / Win%</div>
                  <div className="font-mono-num mt-1 text-sm font-bold">
                    {btSummary.total_trades} / {btSummary.win_rate_pct}%
                  </div>
                </div>
                <div className="glass-tile rounded-xl p-3">
                  <div className="text-slate-400">Net Profit</div>
                  <div
                    className={`font-mono-num mt-1 text-sm font-bold ${
                      btSummary.total_net_profit >= 0 ? "text-emerald-400" : "text-rose-400"
                    }`}
                  >
                    ₹{btSummary.total_net_profit.toFixed(2)}
                  </div>
                </div>
                <div className="glass-tile rounded-xl p-3">
                  <div className="text-slate-400">PF / Sharpe</div>
                  <div className="font-mono-num mt-1 text-sm font-bold">
                    {btSummary.profit_factor} / {btSummary.sharpe_ratio}
                  </div>
                </div>
              </div>
              <div className="rounded-xl border border-white/10 bg-slate-950/60 p-3 space-y-1.5">
                <div className="font-semibold text-slate-200">Slippage Sensitivity</div>
                {btSens.map((row) => (
                  <div key={row.slippage_multiplier} className="font-mono-num flex justify-between text-slate-400">
                    <span>
                      {row.slippage_multiplier}x ({row.effective_slippage_pct}%):
                    </span>
                    <span>
                      {row.total_trades} trades · Net ₹{row.net_profit} · Win {row.win_rate_pct}%
                    </span>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      )}
    </section>
  );
};
