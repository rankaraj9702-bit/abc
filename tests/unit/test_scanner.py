"""Unit tests for the NSE Dynamic Stock Scanner."""

from app.broker.simulator_feed import DEFAULT_NSE_UNIVERSE, MarketSimulatorFeed
from app.core.config import ScannerSettings
from app.market_data.hub import MarketDataHub
from app.scanner.engine import NSEStockScanner


def test_scanner_excludes_penny_high_price_restricted_and_illiquid() -> None:
    hub = MarketDataHub()
    scanner = NSEStockScanner(ScannerSettings(), hub)
    scanner.register_universe(DEFAULT_NSE_UNIVERSE)
    feed = MarketSimulatorFeed(DEFAULT_NSE_UNIVERSE, seed=11)
    quotes = feed.next_batch()
    for q in quotes:
        hub.ingest_quote(q)

    selected, evaluated = scanner.scan(quotes)
    eval_map = {item.symbol: item for item in evaluated}

    assert eval_map["PENNYSTOCK"].passed_filters is False
    assert eval_map["HIGHPRICED"].passed_filters is False
    assert eval_map["RESTRICTEDBE"].passed_filters is False
    assert eval_map["ILLIQUIDMICRO"].passed_filters is False
    assert len(selected) <= 15
    assert all(s.passed_filters for s in selected)
    assert all(20.0 <= s.ltp <= 500.0 for s in selected)


def test_full_nse_universe_loads_and_filters_down_to_top_n() -> None:
    from app.broker.simulator_feed import get_full_nse_universe

    full = get_full_nse_universe()
    assert len(full) > 2000

    hub = MarketDataHub()
    scanner = NSEStockScanner(ScannerSettings(), hub)
    scanner.register_universe(full)
    feed = MarketSimulatorFeed(full, seed=17)
    quotes = feed.next_batch()
    for q in quotes:
        hub.ingest_quote(q)

    selected, evaluated = scanner.scan(quotes)
    assert len(evaluated) == len(full)
    assert len(selected) == 15
    assert all(s.passed_filters for s in selected)
