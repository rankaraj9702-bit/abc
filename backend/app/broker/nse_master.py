"""Loader for the official NSE Equity Master (EQUITY_L.csv) and Nifty 500 sector mapping."""

from __future__ import annotations

import csv
import hashlib
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.broker.simulator_feed import UniverseInstrumentMeta

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
EQUITY_MASTER_CSV = DATA_DIR / "nse_equity_master.csv"
NIFTY500_CSV = DATA_DIR / "nifty500.csv"


def _deterministic_int(symbol: str, mod: int) -> int:
    digest = hashlib.md5(symbol.encode("utf-8")).hexdigest()
    return int(digest[:8], 16) % mod


def load_nifty500_industries() -> dict[str, str]:
    """Return mapping of NSE symbol -> sector/industry from cached Nifty 500 CSV."""
    sectors: dict[str, str] = {}
    if not NIFTY500_CSV.exists():
        return sectors
    with NIFTY500_CSV.open("r", encoding="utf-8", errors="ignore") as f:
        reader = csv.DictReader(f)
        for row in reader:
            sym = (row.get("Symbol") or "").strip().upper()
            ind = (row.get("Industry") or "").strip().upper()
            if sym:
                sectors[sym] = ind or "GENERAL"
    return sectors


def load_full_nse_universe(
    curated: list["UniverseInstrumentMeta"],
    max_stocks: int | None = None,
) -> list["UniverseInstrumentMeta"]:
    """Load all NSE listed equities from local master CSV, preserving curated benchmarks & test edge cases."""
    from app.broker.simulator_feed import UniverseInstrumentMeta

    if not EQUITY_MASTER_CSV.exists():
        return list(curated)

    by_symbol: dict[str, UniverseInstrumentMeta] = {m.symbol: m for m in curated}
    nifty500_sectors = load_nifty500_industries()
    result: list[UniverseInstrumentMeta] = list(curated)

    with EQUITY_MASTER_CSV.open("r", encoding="utf-8", errors="ignore") as f:
        reader = csv.DictReader(f)
        for idx, row in enumerate(reader):
            if max_stocks is not None and len(result) >= max_stocks:
                break
            sym = (row.get("SYMBOL") or "").strip().upper()
            if not sym or sym in by_symbol:
                continue

            name = (row.get("NAME OF COMPANY") or sym).strip()[:120]
            series = (row.get(" SERIES") or row.get("SERIES") or "EQ").strip().upper()
            is_nifty500 = sym in nifty500_sectors
            sector = nifty500_sectors.get(sym, "GENERAL")

            # Synthetic token range 2000000+ (replaced by real Kite tokens on Kite instrument sync)
            token = 2_000_000 + idx
            h = _deterministic_int(sym, 10000)

            # Give Nifty 500 stocks realistic liquid/mid-large profiles across price tiers;
            # non-Nifty-500 cash stocks mostly get smaller market caps / lower ADV so scanner filters them!
            if is_nifty500:
                # ~55% in ₹20–₹500 range, ~45% > ₹500 (to verify price range filtering)
                if h % 10 < 6:
                    base_price = round(45.0 + (h % 440), 2)
                else:
                    base_price = round(520.0 + (h % 2800), 2)
                mcap_cr = round(2500.0 + (h % 85000), 1)
                adv = 600_000 + (h % 12_000_000)
                turnover_cr = round((base_price * adv) / 1e7, 2)
            else:
                # Broad NSE smallcaps/microcaps: mix of < ₹20, ₹20–₹500, > ₹500, and < ₹500 Cr mcap
                if h % 7 == 0:
                    base_price = round(6.0 + (h % 13), 2)
                elif h % 7 <= 4:
                    base_price = round(25.0 + (h % 450), 2)
                else:
                    base_price = round(550.0 + (h % 1800), 2)
                mcap_cr = round(60.0 + (h % 1400), 1)  # Most < ₹500 Cr or low turnover
                adv = 8_000 + (h % 350_000)
                turnover_cr = round((base_price * adv) / 1e7, 2)

            is_restricted = series in {"BE", "BZ", "SM", "ST", "T2T"}
            meta = UniverseInstrumentMeta(
                instrument_token=token,
                symbol=sym,
                name=name,
                sector=sector,
                base_price=base_price,
                market_cap_cr=mcap_cr,
                avg_daily_volume=adv,
                avg_daily_turnover_cr=turnover_cr,
                series=series,
                tick_size=0.05,
                is_restricted=is_restricted,
                is_suspended=False,
            )
            by_symbol[sym] = meta
            result.append(meta)

    return result
