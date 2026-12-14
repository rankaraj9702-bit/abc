import React, { useEffect, useRef, useState } from "react";
import { Filter, Search, Sparkles } from "lucide-react";
import { api, ScannerRow, ScannerSummary } from "../services/api";

interface Props {
  rows: ScannerRow[];
  summary?: ScannerSummary;
  scannerConfig?: Record<string, number>;
  onFiltersApplied: () => Promise<void>;
}

export const LiveScannerTable: React.FC<Props> = ({ rows, summary, scannerConfig, onFiltersApplied }) => {
  const [search, setSearch] = useState("");
  const [filterMode, setFilterMode] = useState<"all" | "passed" | "eligible" | "excluded">("passed");
  const [queriedRows, setQueriedRows] = useState<ScannerRow[] | null>(null);
  const [queriedTotal, setQueriedTotal] = useState<number>(0);

  // Editable scanner filter settings
  const [minPrice, setMinPrice] = useState(20);
  const [maxPrice, setMaxPrice] = useState(500);
  const [minMcap, setMinMcap] = useState(500);
  const [minRelVol, setMinRelVol] = useState(1.5);
  const [maxSpread, setMaxSpread] = useState(0.25);
  const [topN, setTopN] = useState(15);
  const [filterMsg, setFilterMsg] = useState("");
  const lastSyncedScannerRef = useRef<string>("");
  const lastQueryTimeRef = useRef<number>(0);

  const syncFromConfigObj = (sc: Record<string, unknown>) => {
    const key = JSON.stringify([
      sc.min_price,
      sc.max_price,
      sc.min_market_cap_cr,
      sc.min_relative_volume,
      sc.max_spread_pct,
      sc.top_n_stocks
    ]);
    if (key === lastSyncedScannerRef.current) return;
    lastSyncedScannerRef.current = key;
    if (sc.min_price !== undefined) setMinPrice(Number(sc.min_price));
    if (sc.max_price !== undefined) setMaxPrice(Number(sc.max_price));
    if (sc.min_market_cap_cr !== undefined) setMinMcap(Number(sc.min_market_cap_cr));
    if (sc.min_relative_volume !== undefined) setMinRelVol(Number(sc.min_relative_volume));
    if (sc.max_spread_pct !== undefined) setMaxSpread(Number(sc.max_spread_pct));
    if (sc.top_n_stocks !== undefined) setTopN(Number(sc.top_n_stocks));
  };

  useEffect(() => {
    if (scannerConfig) {
      syncFromConfigObj(scannerConfig);
    }
  }, [scannerConfig]);

  useEffect(() => {
    void api
      .getConfig()
      .then((cfg) => {
        if (cfg.scanner) syncFromConfigObj(cfg.scanner);
      })
      .catch(() => {});
  }, []);

  const useDirectLiveRows = search.trim() === "" && (filterMode === "passed" || filterMode === "eligible");

  useEffect(() => {
    if (useDirectLiveRows) {
      return;
    }
    const now = Date.now();
    const delay = now - lastQueryTimeRef.current >= 500 ? 0 : 250;
    const timer = window.setTimeout(() => {
      lastQueryTimeRef.current = Date.now();
      void api
        .queryScannerAll(search, filterMode, 100, 0)
        .then((res) => {
          setQueriedRows(res.rows);
          setQueriedTotal(res.total);
        })
        .catch(() => {});
    }, delay);
    return () => window.clearTimeout(timer);
  }, [search, filterMode, rows, useDirectLiveRows]);

  const applyScannerFilters = async () => {
    setFilterMsg("");
    try {
      await api.updateScannerConfig({
        min_price: minPrice,
        max_price: maxPrice,
        min_market_cap_cr: minMcap,
        min_relative_volume: minRelVol,
        max_spread_pct: maxSpread,
        top_n_stocks: topN
      });
      await onFiltersApplied();
      setFilterMsg("Scanner filters saved & re-scanned across all NSE stocks.");
    } catch (e) {
      setFilterMsg((e as Error).message);
    }
  };

  const liveFilteredRows =
    filterMode === "eligible"
      ? rows.filter((r) => r.eligibility === "ELIGIBLE")
      : rows.filter((r) => r.passed_filters);
  const displayRows = useDirectLiveRows ? liveFilteredRows : (queriedRows ?? liveFilteredRows);
  const totalScanned = summary?.total_scanned ?? rows.length;
  const passedCount = summary?.passed_filters ?? rows.filter((r) => r.passed_filters).length;
  const selectedCount = summary?.selected_count ?? 0;
  const effectiveQueriedTotal = useDirectLiveRows ? displayRows.length : queriedTotal;

  return (
    <section className="glass-panel rounded-2xl p-5 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-base font-bold tracking-tight text-white">
            A. Live Market Scanner (Full NSE Universe)
          </h2>
          <p className="text-xs text-slate-400">
            Scans all <span className="font-mono-num text-slate-200">{totalScanned.toLocaleString()}</span> NSE
            equities and filters by price, market cap, turnover, liquidity, and cost-gated net return
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <span className="font-mono-num rounded-full border border-white/10 bg-slate-900/80 px-3 py-1 text-slate-300">
            {passedCount.toLocaleString()} / {totalScanned.toLocaleString()} Passed
          </span>
          <span className="inline-flex items-center gap-1 rounded-full border border-indigo-400/35 bg-indigo-500/15 px-3 py-1 font-semibold text-indigo-300">
            <Sparkles className="h-3 w-3" /> Top {selectedCount} Monitored
          </span>
        </div>
      </div>

      {/* Editable Scanner Filter Bar */}
      <div className="grid grid-cols-2 gap-2.5 rounded-xl border border-white/10 bg-slate-950/60 p-3.5 text-xs sm:grid-cols-4 lg:grid-cols-7">
        <label className="space-y-1">
          <span className="text-[11px] text-slate-400">Min Price (₹)</span>
          <input
            type="number"
            value={minPrice}
            onChange={(e) => setMinPrice(Number(e.target.value))}
            className="font-mono-num w-full rounded-lg border border-slate-700/80 bg-slate-900/90 px-2.5 py-1.5 text-slate-100 focus:border-indigo-400 focus:outline-none"
          />
        </label>
        <label className="space-y-1">
          <span className="text-[11px] text-slate-400">Max Price (₹)</span>
          <input
            type="number"
            value={maxPrice}
            onChange={(e) => setMaxPrice(Number(e.target.value))}
            className="font-mono-num w-full rounded-lg border border-slate-700/80 bg-slate-900/90 px-2.5 py-1.5 text-slate-100 focus:border-indigo-400 focus:outline-none"
          />
        </label>
        <label className="space-y-1">
          <span className="text-[11px] text-slate-400">Min M.Cap (Cr)</span>
          <input
            type="number"
            value={minMcap}
            onChange={(e) => setMinMcap(Number(e.target.value))}
            className="font-mono-num w-full rounded-lg border border-slate-700/80 bg-slate-900/90 px-2.5 py-1.5 text-slate-100 focus:border-indigo-400 focus:outline-none"
          />
        </label>
        <label className="space-y-1">
          <span className="text-[11px] text-slate-400">Min Rel Vol (x)</span>
          <input
            type="number"
            step="0.1"
            value={minRelVol}
            onChange={(e) => setMinRelVol(Number(e.target.value))}
            className="font-mono-num w-full rounded-lg border border-slate-700/80 bg-slate-900/90 px-2.5 py-1.5 text-slate-100 focus:border-indigo-400 focus:outline-none"
          />
        </label>
        <label className="space-y-1">
          <span className="text-[11px] text-slate-400">Max Spread (%)</span>
          <input
            type="number"
            step="0.05"
            value={maxSpread}
            onChange={(e) => setMaxSpread(Number(e.target.value))}
            className="font-mono-num w-full rounded-lg border border-slate-700/80 bg-slate-900/90 px-2.5 py-1.5 text-slate-100 focus:border-indigo-400 focus:outline-none"
          />
        </label>
        <label className="space-y-1">
          <span className="text-[11px] text-slate-400">Top N (5–20)</span>
          <input
            type="number"
            min={5}
            max={20}
            value={topN}
            onChange={(e) => setTopN(Number(e.target.value))}
            className="font-mono-num w-full rounded-lg border border-slate-700/80 bg-slate-900/90 px-2.5 py-1.5 text-slate-100 focus:border-indigo-400 focus:outline-none"
          />
        </label>
        <div className="flex items-end">
          <button
            onClick={applyScannerFilters}
            className="inline-flex w-full items-center justify-center gap-1.5 rounded-lg bg-gradient-to-r from-indigo-600 to-blue-600 px-3 py-1.5 font-semibold text-white shadow-md shadow-indigo-600/20 transition-all duration-200 hover:from-indigo-500 hover:to-blue-500 active:scale-[0.98]"
          >
            <Filter className="h-3.5 w-3.5" /> Apply Filters
          </button>
        </div>
      </div>

      {filterMsg && <div className="text-xs text-emerald-400">{filterMsg}</div>}

      {/* Search & Status View Tabs */}
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <div className="inline-flex flex-wrap items-center gap-1 rounded-xl border border-white/10 bg-slate-950/70 p-1">
          {(
            [
              ["passed", `Passed (${passedCount})`],
              ["eligible", "Eligible Signals"],
              ["all", `All NSE (${totalScanned})`],
              ["excluded", "Filtered Out"]
            ] as const
          ).map(([key, label]) => (
            <button
              key={key}
              onClick={() => setFilterMode(key)}
              className={`rounded-lg px-2.5 py-1 font-medium transition-all duration-200 ${
                filterMode === key
                  ? "bg-gradient-to-r from-indigo-600 to-blue-600 text-white shadow"
                  : "text-slate-400 hover:text-white"
              }`}
            >
              {label}
            </button>
          ))}
        </div>
        <div className="flex items-center gap-2.5">
          <div className="relative">
            <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-500" />
            <input
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search any NSE symbol..."
              className="w-60 rounded-xl border border-slate-700/80 bg-slate-950/80 py-1.5 pl-8 pr-3 text-xs text-slate-100 placeholder:text-slate-500 focus:border-indigo-400 focus:outline-none"
            />
          </div>
          <span className="font-mono-num text-[11px] text-slate-400">
            {displayRows.length} / {effectiveQueriedTotal.toLocaleString()}
          </span>
        </div>
      </div>

      <div className="max-h-[420px] overflow-auto rounded-xl border border-white/10 bg-slate-950/50">
        <table className="w-full text-left text-xs">
          <thead className="sticky top-0 z-10 border-b border-white/10 bg-slate-900/95 text-[11px] uppercase tracking-wider text-slate-400 backdrop-blur">
            <tr>
              <th className="px-3 py-2.5">Symbol</th>
              <th className="px-3 py-2.5 text-right">LTP (₹)</th>
              <th className="px-3 py-2.5 text-right">Day %</th>
              <th className="px-3 py-2.5 text-right">Bid / Ask</th>
              <th className="px-3 py-2.5 text-right">Spread</th>
              <th className="px-3 py-2.5 text-right">Volume</th>
              <th className="px-3 py-2.5 text-right">Rel Vol</th>
              <th className="px-3 py-2.5 text-right">M.Cap (Cr)</th>
              <th className="px-3 py-2.5">Liquidity</th>
              <th className="px-3 py-2.5 text-center">Signal</th>
              <th className="px-3 py-2.5 text-right">Est. Net (₹)</th>
              <th className="px-3 py-2.5">Eligibility</th>
              <th className="px-3 py-2.5">Filter Notes</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-white/5">
            {displayRows.map((r) => (
              <tr
                key={r.symbol}
                className={`transition-colors ${
                  r.passed_filters ? "hover:bg-indigo-500/[0.06]" : "opacity-55 hover:opacity-80"
                }`}
              >
                <td className="px-3 py-2 font-semibold text-white">
                  <div className="flex items-center gap-1.5">
                    <span>{r.symbol}</span>
                    {r.mover_tag === "TOP_GAINER" && (
                      <span className="rounded bg-emerald-500/20 px-1.5 py-0.5 text-[9px] font-bold text-emerald-300">
                        GAINER
                      </span>
                    )}
                    {r.mover_tag === "TOP_LOSER" && (
                      <span className="rounded bg-rose-500/20 px-1.5 py-0.5 text-[9px] font-bold text-rose-300">
                        LOSER
                      </span>
                    )}
                  </div>
                </td>
                <td className="font-mono-num px-3 py-2 text-right">₹{r.ltp.toFixed(2)}</td>
                <td
                  className={`font-mono-num px-3 py-2 text-right font-semibold ${
                    (r.day_change_pct ?? 0) > 0
                      ? "text-emerald-400"
                      : (r.day_change_pct ?? 0) < 0
                        ? "text-rose-400"
                        : "text-slate-400"
                  }`}
                >
                  {(r.day_change_pct ?? 0) >= 0 ? "+" : ""}
                  {(r.day_change_pct ?? 0).toFixed(2)}%
                </td>
                <td className="font-mono-num px-3 py-2 text-right text-slate-300">
                  {r.best_bid.toFixed(2)} / {r.best_ask.toFixed(2)}
                </td>
                <td className="font-mono-num px-3 py-2 text-right">
                  {r.spread.toFixed(2)} ({r.spread_pct.toFixed(2)}%)
                </td>
                <td className="font-mono-num px-3 py-2 text-right">{r.volume.toLocaleString()}</td>
                <td className="font-mono-num px-3 py-2 text-right">{r.relative_volume.toFixed(2)}x</td>
                <td className="font-mono-num px-3 py-2 text-right">₹{r.market_cap_cr.toLocaleString()}</td>
                <td className="px-3 py-2">
                  <div className="flex items-center gap-1.5">
                    <div className="h-1.5 w-12 overflow-hidden rounded-full bg-slate-800">
                      <div
                        className="h-full rounded-full bg-gradient-to-r from-sky-500 to-emerald-400 transition-all duration-300"
                        style={{ width: `${Math.min(100, Math.max(0, r.liquidity_score))}%` }}
                      />
                    </div>
                    <span className="font-mono-num text-[11px] text-slate-300">{r.liquidity_score.toFixed(0)}</span>
                  </div>
                </td>
                <td className="px-3 py-2 text-center">
                  <span
                    className={`rounded-md px-2 py-0.5 text-[11px] font-bold ${
                      r.strategy_signal === "BUY"
                        ? "bg-emerald-500/20 text-emerald-300"
                        : r.strategy_signal === "SELL"
                        ? "bg-rose-500/20 text-rose-300"
                        : "bg-slate-800 text-slate-400"
                    }`}
                  >
                    {r.strategy_signal}
                  </span>
                </td>
                <td
                  className={`font-mono-num px-3 py-2 text-right font-semibold ${
                    r.estimated_net_profit > 0 ? "text-emerald-400" : "text-rose-400"
                  }`}
                >
                  ₹{r.estimated_net_profit.toFixed(2)}
                </td>
                <td className="px-3 py-2">
                  <span
                    className={`rounded-md px-2 py-0.5 text-[10px] font-semibold ${
                      r.eligibility === "ELIGIBLE"
                        ? "bg-emerald-500/20 text-emerald-300"
                        : r.eligibility === "REJECTED_BY_COST_GATE"
                        ? "bg-amber-500/20 text-amber-300"
                        : "bg-slate-800 text-slate-400"
                    }`}
                  >
                    {r.eligibility}
                  </span>
                </td>
                <td className="px-3 py-2 text-[11px] text-slate-400">
                  {r.rejection_reasons.length > 0 ? r.rejection_reasons.slice(0, 2).join("; ") : "Passed"}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
};
