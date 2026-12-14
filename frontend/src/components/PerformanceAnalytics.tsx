import React from "react";
import { TrendingUp, Receipt, Wallet } from "lucide-react";
import { AnalyticsSummary } from "../services/api";

interface Props {
  analytics: AnalyticsSummary;
}

export const PerformanceAnalytics: React.FC<Props> = ({ analytics }) => {
  const curve =
    analytics.equity_curve.length >= 2
      ? analytics.equity_curve
      : [analytics.starting_capital, analytics.starting_capital];
  const minEq = Math.min(...curve);
  const maxEq = Math.max(...curve);
  const range = Math.max(1, maxEq - minEq);
  const coords = curve.map((val, idx) => {
    const x = (idx / Math.max(1, curve.length - 1)) * 600;
    const y = 110 - ((val - minEq) / range) * 90;
    return { x, y };
  });
  const linePoints = coords.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ");
  const areaPoints = `0,120 ${linePoints} 600,120`;
  const lastPt = coords[coords.length - 1];
  const isEqUp = curve[curve.length - 1] >= curve[0];

  const taxRate = analytics.stcg_tax_rate_pct ?? 20;
  const estStcg = analytics.estimated_stcg_tax ?? 0;
  const actualProfit = analytics.actual_post_tax_profit ?? analytics.realized_net_pnl;
  const grossEarnings = analytics.total_gross_pnl ?? 0;
  const charges = analytics.total_brokerage_and_taxes ?? 0;
  const chargesDrag = Math.min(100, Math.max(0, analytics.charges_drag_pct ?? 0));

  const stats = [
    { label: "Daily Net P&L (Pre-ITR)", value: `₹${analytics.daily_pnl.toFixed(2)}`, positive: analytics.daily_pnl >= 0 },
    {
      label: "Net Before ITR Tax",
      value: `₹${analytics.realized_net_pnl.toFixed(2)}`,
      positive: analytics.realized_net_pnl >= 0
    },
    { label: "Brokerage & Charges", value: `₹${charges.toFixed(2)} (${chargesDrag.toFixed(1)}%)`, positive: false },
    { label: "Total Trades", value: String(analytics.total_trades) },
    { label: "Wins / Losses", value: `${analytics.winning_trades} / ${analytics.losing_trades}` },
    { label: "Win Rate", value: `${analytics.win_rate_pct.toFixed(1)}%` },
    { label: "Avg Profit / Trade", value: `₹${analytics.avg_profit_per_trade.toFixed(2)}` },
    { label: "Avg Loss / Trade", value: `₹${analytics.avg_loss_per_trade.toFixed(2)}` },
    { label: "Profit Factor", value: analytics.profit_factor.toFixed(2) },
    { label: "Max Drawdown", value: `${analytics.max_drawdown_pct.toFixed(2)}%` },
    { label: "Return on Capital", value: `${analytics.return_on_capital_pct.toFixed(2)}%` },
    { label: "Sharpe Ratio", value: analytics.sharpe_ratio.toFixed(2) }
  ];

  return (
    <section className="glass-panel rounded-2xl p-5 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-base font-bold tracking-tight text-white">C. Performance Analytics</h2>
          <p className="text-xs text-slate-400">
            Post-tax take-home profit, brokerage drag, and intraday equity attribution
          </p>
        </div>
        <div className="rounded-xl border border-white/10 bg-slate-950/70 px-3 py-1.5 text-xs text-slate-400">
          Deployed:{" "}
          <span className="font-mono-num font-bold text-indigo-300">
            ₹{analytics.capital_deployed.toLocaleString("en-IN", { minimumFractionDigits: 2 })}
          </span>
        </div>
      </div>

      {/* First row: Actual Post-Tax Profit = Realised Earnings - Brokerage & Charges - 20% STCG */}
      <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-3">
        <div className="group relative overflow-hidden rounded-2xl border border-emerald-500/35 bg-gradient-to-br from-emerald-950/50 via-slate-900/80 to-slate-950 p-4 transition-all duration-300 hover:-translate-y-0.5 hover:border-emerald-400/60 hover:shadow-xl hover:shadow-emerald-500/10">
          <div className="flex items-center justify-between">
            <span className="text-[11px] font-semibold uppercase tracking-wider text-emerald-300">
              1. Actual Profit (Post-STCG)
            </span>
            <Wallet className="h-4 w-4 text-emerald-400 transition-transform duration-300 group-hover:scale-110" />
          </div>
          <div
            className={`font-mono-num mt-2 text-2xl font-extrabold tracking-tight ${
              actualProfit >= 0 ? "text-emerald-400" : "text-rose-400"
            }`}
          >
            ₹{actualProfit.toFixed(2)}
          </div>
          <div className="font-mono-num mt-1.5 text-[11px] text-slate-400">
            = ₹{grossEarnings.toFixed(2)} − ₹{charges.toFixed(2)} − ₹{estStcg.toFixed(2)}
          </div>
        </div>

        <div className="group relative overflow-hidden rounded-2xl border border-slate-700/80 bg-gradient-to-br from-slate-900/90 to-slate-950 p-4 transition-all duration-300 hover:-translate-y-0.5 hover:border-sky-400/50 hover:shadow-xl hover:shadow-sky-500/10">
          <div className="flex items-center justify-between">
            <span className="text-[11px] font-semibold uppercase tracking-wider text-slate-300">
              2. Realised Gross Earnings
            </span>
            <TrendingUp className="h-4 w-4 text-sky-400 transition-transform duration-300 group-hover:scale-110" />
          </div>
          <div
            className={`font-mono-num mt-2 text-2xl font-extrabold tracking-tight ${
              grossEarnings >= 0 ? "text-white" : "text-rose-400"
            }`}
          >
            ₹{grossEarnings.toFixed(2)}
          </div>
          <div className="mt-2 space-y-1">
            <div className="flex justify-between text-[11px] text-amber-300">
              <span>Charges Drag</span>
              <span className="font-mono-num">
                ₹{charges.toFixed(2)} ({chargesDrag.toFixed(1)}%)
              </span>
            </div>
            <div className="h-1.5 w-full overflow-hidden rounded-full bg-slate-800">
              <div
                className="h-full rounded-full bg-gradient-to-r from-amber-500 to-rose-500 transition-all duration-500"
                style={{ width: `${Math.min(100, chargesDrag)}%` }}
              />
            </div>
          </div>
        </div>

        <div className="group relative overflow-hidden rounded-2xl border border-amber-500/35 bg-gradient-to-br from-amber-950/40 via-slate-900/80 to-slate-950 p-4 transition-all duration-300 hover:-translate-y-0.5 hover:border-amber-400/60 hover:shadow-xl hover:shadow-amber-500/10">
          <div className="flex items-center justify-between">
            <span className="text-[11px] font-semibold uppercase tracking-wider text-amber-300">
              3. Flat {taxRate}% STCG Tax (ITR)
            </span>
            <Receipt className="h-4 w-4 text-amber-400 transition-transform duration-300 group-hover:scale-110" />
          </div>
          <div className="font-mono-num mt-2 text-2xl font-extrabold tracking-tight text-amber-400">
            ₹{estStcg.toFixed(2)}
          </div>
          <div className="mt-1.5 text-[11px] text-slate-400">
            Flat {taxRate}% on net realized profit ₹{Math.max(0, analytics.realized_net_pnl).toFixed(2)} (irrespective
            of slab)
          </div>
        </div>
      </div>

      <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3 lg:grid-cols-4">
        {stats.map((s) => (
          <div key={s.label} className="glass-tile rounded-xl p-3">
            <div className="text-[11px] text-slate-400">{s.label}</div>
            <div
              className={`font-mono-num mt-1 text-sm font-bold ${
                s.positive === undefined
                  ? "text-slate-100"
                  : s.positive
                  ? "text-emerald-400"
                  : "text-rose-400"
              }`}
            >
              {s.value}
            </div>
          </div>
        ))}
      </div>

      <div className="rounded-2xl border border-white/10 bg-slate-950/65 p-4">
        <div className="mb-2 flex flex-wrap items-center justify-between gap-2 text-xs">
          <span className="font-semibold text-slate-300">Intraday Equity Curve</span>
          <span className="font-mono-num text-[11px] text-slate-400">
            Min ₹{minEq.toFixed(0)} · Peak ₹{maxEq.toFixed(0)} · Current ₹{curve[curve.length - 1].toFixed(2)}
          </span>
        </div>
        <svg viewBox="0 0 600 124" className="h-28 w-full overflow-visible">
          <defs>
            <linearGradient id="eqGrad" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor={isEqUp ? "#10b981" : "#f43f5e"} stopOpacity="0.38" />
              <stop offset="100%" stopColor={isEqUp ? "#10b981" : "#f43f5e"} stopOpacity="0.0" />
            </linearGradient>
          </defs>
          <line x1="0" y1="30" x2="600" y2="30" stroke="rgba(148,163,184,0.1)" strokeDasharray="4 4" />
          <line x1="0" y1="65" x2="600" y2="65" stroke="rgba(148,163,184,0.1)" strokeDasharray="4 4" />
          <line x1="0" y1="100" x2="600" y2="100" stroke="rgba(148,163,184,0.1)" strokeDasharray="4 4" />
          <polygon fill="url(#eqGrad)" points={areaPoints} />
          <polyline
            fill="none"
            stroke={isEqUp ? "#34d399" : "#fb7185"}
            strokeWidth="2.5"
            strokeLinecap="round"
            strokeLinejoin="round"
            points={linePoints}
          />
          {lastPt && (
            <g>
              <circle
                cx={lastPt.x}
                cy={lastPt.y}
                r="7"
                fill={isEqUp ? "rgba(52,211,153,0.28)" : "rgba(251,113,133,0.28)"}
              />
              <circle cx={lastPt.x} cy={lastPt.y} r="3.5" fill={isEqUp ? "#34d399" : "#fb7185"} />
            </g>
          )}
        </svg>
      </div>
    </section>
  );
};
