import React from "react";
import { ArrowDownRight, ArrowUpRight, LogOut } from "lucide-react";
import { ClosedTrade, OpenPosition } from "../services/api";

interface Props {
  openPositions: OpenPosition[];
  closedTrades: ClosedTrade[];
  onSquareOffAll: () => Promise<void>;
}

export const LiveTradingPanel: React.FC<Props> = ({ openPositions, closedTrades, onSquareOffAll }) => {
  return (
    <section className="glass-panel rounded-2xl p-5 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-base font-bold tracking-tight text-white">B. Live Trading Panel</h2>
          <p className="text-xs text-slate-400">
            Open positions valued at executable BBO minus entry charges and estimated exit costs
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button
            onClick={onSquareOffAll}
            disabled={openPositions.length === 0}
            className="inline-flex items-center gap-1.5 rounded-xl bg-gradient-to-r from-amber-600 to-orange-600 px-3.5 py-1.5 text-xs font-semibold text-white shadow-md shadow-amber-600/20 transition-all duration-200 hover:scale-[1.02] hover:from-amber-500 hover:to-orange-500 disabled:cursor-not-allowed disabled:opacity-35 disabled:hover:scale-100"
          >
            <LogOut className="h-3.5 w-3.5" /> Square Off All ({openPositions.length})
          </button>
          <span className="font-mono-num rounded-full border border-white/10 bg-slate-900/80 px-3 py-1 text-xs text-slate-200">
            {openPositions.length} Open
          </span>
        </div>
      </div>

      <div className="overflow-x-auto rounded-xl border border-white/10 bg-slate-950/50">
        <table className="w-full text-left text-xs">
          <thead className="border-b border-white/10 bg-slate-900/70 text-[11px] uppercase tracking-wider text-slate-400">
            <tr>
              <th className="px-3 py-2.5">Symbol</th>
              <th className="px-3 py-2.5">Side</th>
              <th className="px-3 py-2.5 text-right">Qty</th>
              <th className="px-3 py-2.5 text-right">Entry</th>
              <th className="px-3 py-2.5 text-right">Current</th>
              <th className="px-3 py-2.5 text-right">Gross P&amp;L</th>
              <th className="px-3 py-2.5 text-right">Charges</th>
              <th className="px-3 py-2.5 text-right">Est. Exit</th>
              <th className="px-3 py-2.5 text-right">Net P&amp;L</th>
              <th className="px-3 py-2.5 text-right">SL / Target</th>
              <th className="px-3 py-2.5 text-right">Held</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-white/5">
            {openPositions.length === 0 ? (
              <tr>
                <td colSpan={11} className="py-8 text-center text-slate-500">
                  No open positions. System enters only when multi-factor signal and net profit gates pass.
                </td>
              </tr>
            ) : (
              openPositions.map((p) => (
                <tr key={p.position_id} className="transition-colors hover:bg-indigo-500/5">
                  <td className="px-3 py-2.5 font-semibold text-white">{p.symbol}</td>
                  <td className="px-3 py-2.5">
                    <span
                      className={`inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-[11px] font-semibold ${
                        p.side === "BUY" ? "bg-emerald-500/15 text-emerald-300" : "bg-rose-500/15 text-rose-300"
                      }`}
                    >
                      {p.side === "BUY" ? (
                        <ArrowUpRight className="h-3 w-3" />
                      ) : (
                        <ArrowDownRight className="h-3 w-3" />
                      )}
                      {p.side}
                    </span>
                  </td>
                  <td className="font-mono-num px-3 py-2.5 text-right">{p.quantity}</td>
                  <td className="font-mono-num px-3 py-2.5 text-right">₹{p.entry_price.toFixed(2)}</td>
                  <td className="font-mono-num px-3 py-2.5 text-right">₹{p.current_price.toFixed(2)}</td>
                  <td className="font-mono-num px-3 py-2.5 text-right">₹{p.gross_pnl.toFixed(2)}</td>
                  <td className="font-mono-num px-3 py-2.5 text-right text-amber-300">
                    ₹{p.entry_charges.toFixed(2)}
                  </td>
                  <td className="font-mono-num px-3 py-2.5 text-right text-amber-300">
                    ₹{p.estimated_exit_costs.toFixed(2)}
                  </td>
                  <td
                    className={`font-mono-num px-3 py-2.5 text-right font-bold ${
                      p.net_pnl >= 0 ? "text-emerald-400" : "text-rose-400"
                    }`}
                  >
                    ₹{p.net_pnl.toFixed(2)}
                  </td>
                  <td className="font-mono-num px-3 py-2.5 text-right text-slate-300">
                    {p.stop_loss.toFixed(2)} / {p.target_price.toFixed(2)}
                  </td>
                  <td className="font-mono-num px-3 py-2.5 text-right text-slate-400">
                    {p.holding_duration_sec}s
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>

      {closedTrades.length > 0 && (
        <div className="space-y-2">
          <h3 className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
            Recent Closed Trades ({closedTrades.length})
          </h3>
          <div className="max-h-52 overflow-y-auto rounded-xl border border-white/10 bg-slate-950/50">
            <table className="w-full text-left text-xs">
              <thead className="sticky top-0 border-b border-white/10 bg-slate-900/95 text-[11px] uppercase tracking-wider text-slate-400">
                <tr>
                  <th className="px-3 py-2">Symbol</th>
                  <th className="px-3 py-2">Side</th>
                  <th className="px-3 py-2 text-right">Qty</th>
                  <th className="px-3 py-2 text-right">Entry → Exit</th>
                  <th className="px-3 py-2 text-right">Charges</th>
                  <th className="px-3 py-2 text-right">Net P&amp;L</th>
                  <th className="px-3 py-2">Exit Reason</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-white/5">
                {closedTrades.slice(0, 20).map((t) => (
                  <tr key={t.transaction_id} className="transition-colors hover:bg-white/[0.03]">
                    <td className="px-3 py-2 font-semibold text-slate-100">{t.symbol}</td>
                    <td className="px-3 py-2 text-slate-300">{t.side}</td>
                    <td className="font-mono-num px-3 py-2 text-right">{t.quantity}</td>
                    <td className="font-mono-num px-3 py-2 text-right text-slate-300">
                      ₹{t.entry_price.toFixed(2)} → ₹{t.exit_price.toFixed(2)}
                    </td>
                    <td className="font-mono-num px-3 py-2 text-right text-amber-300">
                      ₹{t.total_charges.toFixed(2)}
                    </td>
                    <td
                      className={`font-mono-num px-3 py-2 text-right font-semibold ${
                        t.net_pnl >= 0 ? "text-emerald-400" : "text-rose-400"
                      }`}
                    >
                      ₹{t.net_pnl.toFixed(2)} ({t.net_return_pct.toFixed(2)}%)
                    </td>
                    <td className="px-3 py-2">
                      <span className="rounded-md bg-slate-800/80 px-2 py-0.5 text-[11px] text-slate-300">
                        {t.exit_reason}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </section>
  );
};
