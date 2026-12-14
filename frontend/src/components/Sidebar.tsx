import React from "react";
import {
  Activity,
  BarChart3,
  Briefcase,
  ChevronLeft,
  ChevronRight,
  Coins,
  LayoutDashboard,
  LogOut,
  Play,
  Radar,
  RefreshCw,
  ShieldAlert,
  Square
} from "lucide-react";
import { DashboardSnapshot } from "../services/api";

export type WorkspaceView = "overview" | "scanner" | "trading" | "analytics" | "lab";

interface Props {
  activeView: WorkspaceView;
  onSelectView: (view: WorkspaceView) => void;
  collapsed: boolean;
  onToggleCollapse: () => void;
  mobileOpen: boolean;
  onCloseMobile: () => void;
  snapshot: DashboardSnapshot;
  onStart: () => Promise<void>;
  onStop: () => Promise<void>;
  onSquareOffAll: () => Promise<void>;
  onEmergencyStop: () => Promise<void>;
  onReconcile: () => Promise<void>;
}

export const Sidebar: React.FC<Props> = ({
  activeView,
  onSelectView,
  collapsed,
  onToggleCollapse,
  mobileOpen,
  onCloseMobile,
  snapshot,
  onStart,
  onStop,
  onSquareOffAll,
  onEmergencyStop,
  onReconcile
}) => {
  const status = snapshot.system_status;
  const analytics = snapshot.analytics;
  const openCount = snapshot.open_positions.length;
  const actualProfit = analytics.actual_post_tax_profit ?? analytics.realized_net_pnl;
  const tradesToday = Number(status.risk_status?.trades_today || 0);
  const maxTrades = Number(
    (status.risk_status?.limits as Record<string, number> | undefined)?.max_trades_per_day || 30
  );

  const navItems: Array<{
    id: WorkspaceView;
    label: string;
    badge?: string;
    icon: React.FC<{ className?: string }>;
  }> = [
    { id: "overview", label: "Overview", icon: LayoutDashboard },
    {
      id: "scanner",
      label: "NSE Scanner",
      badge: `${snapshot.scanner_summary?.passed_filters ?? 0}`,
      icon: Radar
    },
    {
      id: "trading",
      label: "Positions & Trades",
      badge: openCount > 0 ? `${openCount} open` : undefined,
      icon: Briefcase
    },
    { id: "analytics", label: "Analytics & STCG", icon: BarChart3 },
    { id: "lab", label: "Funds, Fees & Test", icon: Coins }
  ];

  const handleNav = (view: WorkspaceView) => {
    onSelectView(view);
    onCloseMobile();
  };

  return (
    <>
      {mobileOpen && (
        <div
          onClick={onCloseMobile}
          className="fixed inset-0 z-40 bg-black/70 backdrop-blur-sm lg:hidden"
        />
      )}
      <aside
        className={`fixed inset-y-0 left-0 z-50 flex flex-col border-r border-white/10 bg-[#060a17]/95 backdrop-blur-xl transition-all duration-300 lg:sticky lg:top-0 lg:h-screen ${
          collapsed ? "w-[74px]" : "w-[265px]"
        } ${mobileOpen ? "translate-x-0" : "-translate-x-full lg:translate-x-0"}`}
      >
        {/* Top brand + collapse button */}
        <div className="flex items-center justify-between border-b border-white/10 px-3.5 py-3.5">
          <div className="flex items-center gap-2.5 overflow-hidden">
            <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl border border-indigo-400/30 bg-gradient-to-br from-indigo-500/25 to-emerald-500/20">
              <Activity className="h-5 w-5 text-indigo-300" />
            </div>
            {!collapsed && (
              <div className="min-w-0">
                <div className="truncate text-xs font-bold text-white">Kite Algo Desk</div>
                <div className="truncate text-[10px] text-slate-400">NSE Cost-Aware MIS</div>
              </div>
            )}
          </div>
          <button
            onClick={onToggleCollapse}
            title={collapsed ? "Expand side panel" : "Collapse side panel"}
            className="hidden rounded-lg border border-white/10 bg-slate-900/80 p-1.5 text-slate-400 transition hover:text-white lg:inline-flex"
          >
            {collapsed ? <ChevronRight className="h-3.5 w-3.5" /> : <ChevronLeft className="h-3.5 w-3.5" />}
          </button>
        </div>

        {/* Navigation links */}
        <nav className="flex-1 space-y-1 overflow-y-auto px-2.5 py-3">
          {!collapsed && (
            <div className="px-2 pb-1 text-[10px] font-semibold uppercase tracking-wider text-slate-500">
              Workspace
            </div>
          )}
          {navItems.map((item) => {
            const Icon = item.icon;
            const active = activeView === item.id;
            return (
              <button
                key={item.id}
                onClick={() => handleNav(item.id)}
                title={collapsed ? item.label : undefined}
                className={`flex w-full items-center justify-between rounded-xl px-3 py-2.5 text-xs font-medium transition-all duration-200 ${
                  active
                    ? "bg-gradient-to-r from-indigo-600/90 to-blue-600/90 text-white shadow-lg shadow-indigo-600/20"
                    : "text-slate-400 hover:bg-white/[0.05] hover:text-slate-100"
                }`}
              >
                <span className="flex items-center gap-2.5 overflow-hidden">
                  <Icon className="h-4 w-4 shrink-0" />
                  {!collapsed && <span className="truncate">{item.label}</span>}
                </span>
                {!collapsed && item.badge && (
                  <span
                    className={`font-mono-num rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                      active ? "bg-white/20 text-white" : "bg-slate-800 text-slate-300"
                    }`}
                  >
                    {item.badge}
                  </span>
                )}
              </button>
            );
          })}

          {/* Live Telemetry Card */}
          {!collapsed && (
            <div className="mt-4 space-y-2.5 rounded-2xl border border-white/10 bg-slate-950/75 p-3 text-xs">
              <div className="flex items-center justify-between">
                <span className="text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                  Live Telemetry
                </span>
                <span
                  className={`rounded-full px-2 py-0.5 text-[10px] font-bold uppercase ${
                    status.trading_mode === "live"
                      ? "bg-rose-500/20 text-rose-300"
                      : "bg-indigo-500/20 text-indigo-300"
                  }`}
                >
                  {status.trading_mode}
                </span>
              </div>

              <div className="space-y-1.5 text-[11px]">
                <div className="flex justify-between">
                  <span className="text-slate-400">Available</span>
                  <span className="font-mono-num font-semibold text-emerald-400">
                    ₹{status.available_capital.toLocaleString("en-IN", { maximumFractionDigits: 0 })}
                  </span>
                </div>
                <div className="flex justify-between">
                  <span className="text-slate-400">Deployed</span>
                  <span className="font-mono-num text-slate-200">
                    ₹{analytics.capital_deployed.toLocaleString("en-IN", { maximumFractionDigits: 0 })}
                  </span>
                </div>
                <div className="flex justify-between">
                  <span className="text-slate-400">Actual Profit</span>
                  <span
                    className={`font-mono-num font-bold ${
                      actualProfit >= 0 ? "text-emerald-400" : "text-rose-400"
                    }`}
                  >
                    ₹{actualProfit.toFixed(2)}
                  </span>
                </div>
                <div className="flex justify-between">
                  <span className="text-slate-400">Win Rate</span>
                  <span className="font-mono-num text-slate-200">{analytics.win_rate_pct.toFixed(1)}%</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-slate-400">Trades Today</span>
                  <span className="font-mono-num text-slate-200">
                    {tradesToday} / {maxTrades}
                  </span>
                </div>
                <div className="flex justify-between">
                  <span className="text-slate-400">Market (IST)</span>
                  <span className={status.nse_market_open ? "text-emerald-400 font-semibold" : "text-slate-400"}>
                    {status.nse_market_open ? "OPEN" : "CLOSED"}
                  </span>
                </div>
                <div className="flex justify-between">
                  <span className="text-slate-400">Feed Source</span>
                  <span
                    className={`font-semibold ${
                      status.feed_source === "ZERODHA_KITE"
                        ? "text-emerald-400"
                        : status.feed_source === "NSE_PUBLIC_LIVE"
                          ? "text-sky-400"
                          : "text-amber-400"
                    }`}
                  >
                    {status.feed_source === "ZERODHA_KITE"
                      ? "Kite Live"
                      : status.feed_source === "NSE_PUBLIC_LIVE"
                        ? "NSE Public Live"
                        : "Simulator"}
                  </span>
                </div>
                <div className="flex justify-between">
                  <span className="text-slate-400">Kite Link</span>
                  <span className={status.kite_api_connected ? "text-emerald-400" : "text-amber-400"}>
                    {status.kite_api_connected ? "Connected" : "Offline"}
                  </span>
                </div>
              </div>
            </div>
          )}
        </nav>

        {/* Bottom quick actions */}
        <div className="space-y-1.5 border-t border-white/10 p-2.5 text-xs">
          {!status.trading_engine_running ? (
            <button
              onClick={onStart}
              title="Start Engine"
              className="flex w-full items-center justify-center gap-1.5 rounded-xl bg-gradient-to-r from-emerald-600 to-teal-600 px-3 py-2 font-semibold text-white shadow transition hover:from-emerald-500 hover:to-teal-500"
            >
              <Play className="h-3.5 w-3.5 shrink-0" />
              {!collapsed && <span>Start Engine</span>}
            </button>
          ) : (
            <button
              onClick={onStop}
              title="Pause Engine"
              className="flex w-full items-center justify-center gap-1.5 rounded-xl border border-white/15 bg-slate-800 px-3 py-2 font-semibold text-white transition hover:bg-slate-700"
            >
              <Square className="h-3.5 w-3.5 shrink-0" />
              {!collapsed && <span>Pause Engine</span>}
            </button>
          )}

          <button
            onClick={onSquareOffAll}
            disabled={openCount === 0}
            title="Square Off All"
            className="flex w-full items-center justify-center gap-1.5 rounded-xl bg-amber-600/90 px-3 py-1.5 font-semibold text-white transition hover:bg-amber-500 disabled:cursor-not-allowed disabled:opacity-35"
          >
            <LogOut className="h-3.5 w-3.5 shrink-0" />
            {!collapsed && <span>Square Off ({openCount})</span>}
          </button>

          {status.kite_api_connected && (
            <button
              onClick={onReconcile}
              title="Reconcile Kite MIS Positions"
              className="flex w-full items-center justify-center gap-1.5 rounded-xl border border-indigo-400/30 bg-indigo-500/15 px-3 py-1.5 font-semibold text-indigo-200 transition hover:bg-indigo-500/25"
            >
              <RefreshCw className="h-3.5 w-3.5 shrink-0" />
              {!collapsed && <span>Reconcile Kite</span>}
            </button>
          )}

          <button
            onClick={onEmergencyStop}
            title="Emergency Stop"
            className="flex w-full items-center justify-center gap-1.5 rounded-xl bg-rose-600/90 px-3 py-1.5 font-bold text-white transition hover:bg-rose-500"
          >
            <ShieldAlert className="h-3.5 w-3.5 shrink-0" />
            {!collapsed && <span>Emergency Stop</span>}
          </button>
        </div>
      </aside>
    </>
  );
};
