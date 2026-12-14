import React, { useEffect, useState } from "react";
import { Activity, Cpu, Menu, ShieldCheck } from "lucide-react";
import { api, connectDashboardSocket, DashboardSnapshot } from "./services/api";
import { Sidebar, WorkspaceView } from "./components/Sidebar";
import { SystemStatusPanel } from "./components/SystemStatusPanel";
import { LiveScannerTable } from "./components/LiveScannerTable";
import { LiveTradingPanel } from "./components/LiveTradingPanel";
import { PerformanceAnalytics } from "./components/PerformanceAnalytics";
import { ConfigAndFeeLab } from "./components/ConfigAndFeeLab";

export const App: React.FC = () => {
  const [snapshot, setSnapshot] = useState<DashboardSnapshot | null>(null);
  const [error, setError] = useState<string>("");
  const [notice, setNotice] = useState<string>("");
  const [activeView, setActiveView] = useState<WorkspaceView>("overview");
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);

  const refresh = async () => {
    try {
      const data = await api.getDashboard();
      setSnapshot(data);
      setError("");
    } catch (e) {
      setError((e as Error).message);
    }
  };

  useEffect(() => {
    void refresh();
    let ws: WebSocket | null = null;
    let timer: number | undefined;
    let disposed = false;

    const connect = () => {
      if (disposed) return;
      ws = connectDashboardSocket((data) => {
        setSnapshot(data);
        setError("");
      });
      ws.onclose = () => {
        if (!disposed) {
          timer = window.setTimeout(connect, 2000);
        }
      };
    };

    connect();
    return () => {
      disposed = true;
      if (timer) window.clearTimeout(timer);
      ws?.close();
    };
  }, []);

  const runAction = async (fn: () => Promise<void>) => {
    try {
      setError("");
      setNotice("");
      await fn();
    } catch (e) {
      setError((e as Error).message);
    }
  };

  if (!snapshot) {
    return (
      <div className="flex min-h-screen flex-col items-center justify-center gap-4 text-slate-300">
        <div className="relative flex h-12 w-12 items-center justify-center">
          <span className="animate-beacon absolute inline-flex h-full w-full rounded-full bg-indigo-500/40" />
          <Cpu className="relative h-6 w-6 text-indigo-400" />
        </div>
        <div className="text-sm font-medium tracking-wide">
          {error ? `Backend unavailable: ${error}` : "Initializing NSE Kite Algorithmic Trading Terminal..."}
        </div>
      </div>
    );
  }

  const isRunning = snapshot.system_status.trading_engine_running;
  const mode = snapshot.system_status.trading_mode;

  return (
    <div className="flex min-h-screen text-slate-100">
      <Sidebar
        activeView={activeView}
        onSelectView={setActiveView}
        collapsed={sidebarCollapsed}
        onToggleCollapse={() => setSidebarCollapsed((c) => !c)}
        mobileOpen={mobileMenuOpen}
        onCloseMobile={() => setMobileMenuOpen(false)}
        snapshot={snapshot}
        onStart={() =>
          runAction(async () => {
            await api.startEngine();
            await refresh();
          })
        }
        onStop={() =>
          runAction(async () => {
            await api.stopEngine();
            await refresh();
          })
        }
        onSquareOffAll={() =>
          runAction(async () => {
            const res = await api.squareOffAll();
            setNotice(`Squared off ${res.positions_closed} position(s).`);
            await refresh();
          })
        }
        onEmergencyStop={() =>
          runAction(async () => {
            await api.emergencyStop("Manual Emergency Stop from Side Panel");
            await refresh();
          })
        }
        onReconcile={() =>
          runAction(async () => {
            const res = await api.reconcileBroker();
            setNotice(
              res.reconciled
                ? "Kite MIS positions match local portfolio cleanly."
                : `Reconciliation mismatch detected (${res.mismatches.length}). Check Risk Events!`
            );
            await refresh();
          })
        }
      />

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-30 border-b border-white/10 bg-[#060a17]/80 backdrop-blur-xl">
          <div className="accent-shimmer h-[2px] w-full" />
          <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3 px-5 py-3">
            <div className="flex items-center gap-3">
              <button
                onClick={() => setMobileMenuOpen(true)}
                className="rounded-lg border border-white/10 bg-slate-900/80 p-1.5 text-slate-300 hover:text-white lg:hidden"
                aria-label="Open side panel"
              >
                <Menu className="h-4 w-4" />
              </button>
              <div className="flex h-8 w-8 items-center justify-center rounded-lg border border-indigo-400/30 bg-indigo-500/15 lg:hidden">
                <Activity className="h-4 w-4 text-indigo-300" />
              </div>
              <div>
                <div className="flex flex-wrap items-center gap-2">
                  <h1 className="bg-gradient-to-r from-white via-slate-100 to-indigo-200 bg-clip-text text-base font-bold tracking-tight text-transparent sm:text-lg">
                    NSE Kite Cost-Aware Algorithmic Trading
                  </h1>
                  <span
                    className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[10px] font-bold uppercase tracking-wider ${
                      mode === "live"
                        ? "border-rose-500/40 bg-rose-500/15 text-rose-300"
                        : mode === "paper"
                        ? "border-indigo-400/40 bg-indigo-500/15 text-indigo-200"
                        : "border-slate-500/40 bg-slate-500/15 text-slate-300"
                    }`}
                  >
                    <span
                      className={`h-1.5 w-1.5 rounded-full ${
                        isRunning ? "animate-pulse bg-emerald-400" : "bg-amber-400"
                      }`}
                    />
                    {mode} {isRunning ? "· LIVE LOOP" : "· STANDBY"}
                  </span>
                </div>
                <p className="text-[11px] text-slate-400">
                  Zerodha Fee Schedule{" "}
                  <span className="font-mono-num text-slate-300">
                    {String(snapshot.fee_schedule.effective_date)}
                  </span>{" "}
                  · View: <span className="capitalize text-indigo-300">{activeView}</span>
                </p>
              </div>
            </div>

            <div className="flex items-center gap-2.5 text-xs">
              <span className="hidden items-center gap-1.5 rounded-lg border border-emerald-500/20 bg-emerald-500/10 px-2.5 py-1 text-[11px] text-emerald-300 sm:inline-flex">
                <ShieldCheck className="h-3.5 w-3.5" /> Cost &amp; Risk Gated
              </span>
              <span className="font-mono-num rounded-lg border border-white/10 bg-slate-900/70 px-2.5 py-1 text-[11px] text-slate-300">
                {new Date(snapshot.timestamp).toLocaleTimeString()}
              </span>
            </div>
          </div>
        </header>

        <main className="mx-auto w-full max-w-7xl space-y-6 p-5">
          {error && (
            <div className="animate-fade-up flex items-center justify-between rounded-xl border border-rose-500/40 bg-rose-950/70 px-4 py-2.5 text-xs text-rose-200">
              <span>{error}</span>
              <button onClick={() => setError("")} className="font-semibold text-rose-300 underline hover:text-white">
                Dismiss
              </button>
            </div>
          )}
          {notice && (
            <div className="animate-fade-up flex items-center justify-between rounded-xl border border-emerald-500/40 bg-emerald-950/50 px-4 py-2.5 text-xs text-emerald-200">
              <span>{notice}</span>
              <button onClick={() => setNotice("")} className="font-semibold text-emerald-300 underline hover:text-white">
                Dismiss
              </button>
            </div>
          )}

          {(activeView === "overview" || activeView === "trading") && (
            <div className="animate-fade-up-1">
              <SystemStatusPanel
                status={snapshot.system_status}
                openPositionsCount={snapshot.open_positions.length}
                riskEvents={snapshot.risk_events}
                onStart={() =>
                  runAction(async () => {
                    await api.startEngine();
                    await refresh();
                  })
                }
                onStop={() =>
                  runAction(async () => {
                    await api.stopEngine();
                    await refresh();
                  })
                }
                onStep={() =>
                  runAction(async () => {
                    const next = await api.stepEngine();
                    setSnapshot(next);
                  })
                }
                onSquareOffAll={() =>
                  runAction(async () => {
                    await api.squareOffAll();
                    await refresh();
                  })
                }
                onEmergencyStop={() =>
                  runAction(async () => {
                    await api.emergencyStop("Manual Emergency Stop from Dashboard");
                    await refresh();
                  })
                }
                onResetEmergency={() =>
                  runAction(async () => {
                    await api.resetEmergencyStop();
                    await refresh();
                  })
                }
                onResetRiskLock={() =>
                  runAction(async () => {
                    await api.resetRiskLock();
                    await refresh();
                  })
                }
                onSwitchMode={async (targetMode, confirmLive, passphrase) => {
                  await api.switchMode(targetMode, confirmLive, passphrase);
                  await refresh();
                }}
              />
            </div>
          )}

          {(activeView === "overview" || activeView === "analytics") && (
            <div className="animate-fade-up-2">
              <PerformanceAnalytics analytics={snapshot.analytics} />
            </div>
          )}

          {(activeView === "overview" || activeView === "trading") && (
            <div className="animate-fade-up-3">
              <LiveTradingPanel
                openPositions={snapshot.open_positions}
                closedTrades={snapshot.closed_trades}
                onSquareOffAll={() =>
                  runAction(async () => {
                    await api.squareOffAll();
                    await refresh();
                  })
                }
              />
            </div>
          )}

          {(activeView === "overview" || activeView === "scanner") && (
            <div className="animate-fade-up-4">
              <LiveScannerTable
                rows={snapshot.scanner}
                summary={snapshot.scanner_summary}
                scannerConfig={snapshot.scanner_config}
                onFiltersApplied={refresh}
              />
            </div>
          )}

          {(activeView === "overview" || activeView === "lab") && (
            <div className="animate-fade-up-5">
              <ConfigAndFeeLab
                status={snapshot.system_status}
                openPositionsCount={snapshot.open_positions.length}
                onUpdated={refresh}
              />
            </div>
          )}
        </main>
      </div>
    </div>
  );
};

export default App;
