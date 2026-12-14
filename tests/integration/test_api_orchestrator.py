"""Integration tests for FastAPI routes and TradingOrchestrator safety invariants."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import app


def test_api_boots_in_paper_and_blocks_unauthorized_live_mode(tmp_path: Path, monkeypatch) -> None:
    db_file = tmp_path / "test_algo.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file.as_posix()}")
    monkeypatch.setenv("SYNC_DATABASE_URL", f"sqlite:///{db_file.as_posix()}")
    get_settings.cache_clear()

    with TestClient(app) as client:
        health = client.get("/api/v1/health")
        assert health.status_code == 200
        assert health.json()["mode"] == "paper"

        # Switching to LIVE without acknowledgement & passphrase must return 403
        bad_live = client.post(
            "/api/v1/engine/mode",
            json={"mode": "live", "confirm_live_acknowledgement": False, "passphrase": "wrong"},
        )
        assert bad_live.status_code == 403

        # Preview fees endpoint returns full Zerodha breakdown
        fee_res = client.post(
            "/api/v1/fees/preview",
            json={
                "symbol": "TATASTEEL",
                "side": "BUY",
                "product": "MIS",
                "quantity": 100,
                "entry_price": 150.0,
                "exit_price": 151.0,
            },
        )
        assert fee_res.status_code == 200
        payload = fee_res.json()
        assert payload["eligible"] is True
        assert payload["estimated_net_profit"] > 0

        # Paper capital editor works before starting and blocks while running
        cap_res = client.put(
            "/api/v1/portfolio/paper-capital",
            json={
                "starting_capital": 25000.0,
                "max_capital_deployed": 20000.0,
                "max_capital_per_trade": 8000.0,
                "reset_session": True,
            },
        )
        assert cap_res.status_code == 200
        assert cap_res.json()["available_capital"] == 25000.0

        # Step cycle and emergency stop
        step_res = client.post("/api/v1/engine/step")
        assert step_res.status_code == 200
        assert step_res.json()["system_status"]["available_capital"] == 25000.0
        stop_res = client.post("/api/v1/engine/emergency-stop", json={"reason": "test stop"})
        assert stop_res.status_code == 200
        assert stop_res.json()["emergency_stopped"] is True

        # Broker account status when unconfigured
        acc_res = client.get("/api/v1/broker/account")
        assert acc_res.status_code == 200
        assert acc_res.json()["connected"] is False
        assert acc_res.json()["configured"] is False


async def test_orchestrator_kite_instrument_sync_and_account_summary(tmp_path: Path, monkeypatch) -> None:
    from app.core.orchestrator import TradingOrchestrator

    db_file = tmp_path / "test_kite_sync.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file.as_posix()}")
    monkeypatch.setenv("SYNC_DATABASE_URL", f"sqlite:///{db_file.as_posix()}")
    get_settings.cache_clear()

    orch = TradingOrchestrator(get_settings())

    async def fake_instruments() -> list[dict]:
        return [
            {
                "instrument_token": 738561,
                "exchange_token": 2885,
                "tradingsymbol": "TATASTEEL",
                "name": "Tata Steel Ltd",
                "exchange": "NSE",
                "segment": "NSE",
                "instrument_type": "EQ",
                "tick_size": 0.05,
                "lot_size": 1,
            }
        ]

    async def fake_profile() -> dict:
        return {"user_id": "ZR1234", "user_name": "Test Trader", "email": "t@example.com", "broker": "ZERODHA"}

    async def fake_margin() -> float:
        return 125_000.0

    async def fake_holdings() -> list[dict]:
        return [{"tradingsymbol": "TATASTEEL", "quantity": 10}]

    async def fake_positions() -> dict:
        return {"net": []}

    orch.kite_client._connected = True
    orch.kite_client._access_token = "demo-token"
    monkeypatch.setattr(orch.kite_client, "fetch_nse_instruments", fake_instruments)
    monkeypatch.setattr(orch.kite_client, "get_profile", fake_profile)
    monkeypatch.setattr(orch.kite_client, "get_available_equity_margin", fake_margin)
    monkeypatch.setattr(orch.kite_client, "get_holdings", fake_holdings)
    monkeypatch.setattr(orch.kite_client, "get_positions", fake_positions)

    sync_res = await orch.sync_kite_instruments()
    assert sync_res["synced_nse_equities"] == 1
    assert sync_res["mapped_watchlist"] == 1

    summary = await orch.get_broker_account_summary()
    assert summary["connected"] is True
    assert summary["user_id"] == "ZR1234"
    assert summary["available_equity_margin"] == 125_000.0
    assert len(summary["holdings"]) == 1

    # Syncing Demat funds in LIVE mode aligns portfolio and risk capital to real Zerodha margin
    from app.core.types import TradingMode

    async def fake_verify() -> bool:
        return True

    async def fake_margin_small() -> float:
        return 18_500.0

    monkeypatch.setattr(orch.kite_client, "verify_connection", fake_verify)
    monkeypatch.setattr(orch.kite_client, "get_available_equity_margin", fake_margin_small)
    monkeypatch.setattr(orch, "start_kite_streaming", fake_verify)
    passphrase = get_settings().live_trading_auth_passphrase.get_secret_value()
    await orch.switch_mode(TradingMode.LIVE, confirm_live=True, passphrase=passphrase)
    assert orch.portfolio.available_capital == 18_500.0
    assert orch.risk_engine.settings.max_capital_deployed <= 18_500.0


async def test_square_off_all_closes_positions_without_emergency_lock(tmp_path: Path, monkeypatch) -> None:
    from app.core.orchestrator import TradingOrchestrator
    from app.core.types import ExitReason, OrderSide

    db_file = tmp_path / "test_square_off.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file.as_posix()}")
    monkeypatch.setenv("SYNC_DATABASE_URL", f"sqlite:///{db_file.as_posix()}")
    get_settings.cache_clear()

    orch = TradingOrchestrator(get_settings())
    await orch.step_cycle()
    orch.portfolio.open_position(
        symbol="TATASTEEL",
        instrument_token=738561,
        sector="METALS",
        mode="paper",
        side=OrderSide.BUY,
        quantity=50,
        entry_price=150.0,
        stop_loss=149.0,
        target_price=152.0,
    )
    assert len(orch.portfolio.open_positions) == 1

    res = await orch.square_off_all()
    assert res["squared_off"] is True
    assert res["positions_closed"] == 1
    assert len(orch.portfolio.open_positions) == 0
    assert orch.risk_engine.is_emergency_stopped is False
    assert orch.portfolio.closed_trades[-1].exit_reason == ExitReason.MANUAL


def test_kite_ws_normalize_tick_and_round_to_tick() -> None:
    from datetime import datetime, timezone
    from app.broker.kite_client import KiteBrokerClient
    from app.broker.kite_ws import KiteWebSocketManager
    from app.market_data.hub import MarketDataHub

    assert KiteBrokerClient.round_to_tick(150.03) == 150.05
    assert KiteBrokerClient.round_to_tick(150.02) == 150.00
    assert KiteBrokerClient.round_to_tick(99.98) == 100.00

    hub = MarketDataHub()

    async def _noop(_quote) -> None:
        return None

    mgr = KiteWebSocketManager(
        api_key="k",
        access_token="t",
        token_symbol_map={738561: "RELIANCE"},
        on_quote=_noop,
    )
    # Naive IST timestamp (10:00:00 IST == 04:30:00 UTC)
    naive_ist = datetime(2026, 6, 15, 10, 0, 0)
    quote = mgr._normalize_tick(
        {
            "instrument_token": 738561,
            "last_price": 2950.10,
            "volume_traded": 120000,
            "exchange_timestamp": naive_ist,
            "ohlc": {"open": 2940.0, "high": 2960.0, "low": 2935.0, "close": 2942.0},
            "depth": {
                "buy": [{"price": 2950.05, "quantity": 500, "orders": 3}],
                "sell": [{"price": 2950.15, "quantity": 400, "orders": 2}],
            },
        }
    )
    assert quote is not None
    assert quote.symbol == "RELIANCE"
    assert quote.is_synthetic is False
    assert quote.timestamp.tzinfo == timezone.utc
    assert quote.timestamp.hour == 4 and quote.timestamp.minute == 30

    # Ensure MarketDataHub stores it cleanly and computes micro-momentum without naive/aware TypeError
    hub.ingest_quote(quote)
    momentum = hub.compute_micro_momentum("RELIANCE", 5)
    assert momentum.interval_sec == 5
    assert momentum.available is False  # only 1 tick ingested so far


@pytest.mark.asyncio
async def test_live_mode_switch_purges_synthetic_blocks_paper_positions_and_reconciles(
    tmp_path: Path, monkeypatch
) -> None:
    from app.core.orchestrator import TradingOrchestrator
    from app.core.types import MarketQuote, OrderSide, TradingMode

    db_file = tmp_path / "test_live_switch.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file.as_posix()}")
    monkeypatch.setenv("SYNC_DATABASE_URL", f"sqlite:///{db_file.as_posix()}")
    monkeypatch.setenv("LIVE_TRADING_AUTH_PASSPHRASE", "secret-live-pass")
    get_settings.cache_clear()

    orch = TradingOrchestrator(get_settings())
    await orch.step_cycle()
    # Synthetic quotes exist after paper step_cycle
    assert any(q.is_synthetic for q in orch.market_hub.all_quotes())

    # Open a paper position and confirm switching to LIVE is blocked
    orch.portfolio.open_position(
        symbol="TATASTEEL",
        instrument_token=738561,
        sector="METALS",
        mode="paper",
        side=OrderSide.BUY,
        quantity=10,
        entry_price=150.0,
        stop_loss=149.0,
        target_price=152.0,
    )
    with pytest.raises(PermissionError):
        await orch.switch_mode(TradingMode.LIVE, confirm_live=True, passphrase="secret-live-pass")

    # Close the paper position before switching to LIVE
    await orch.square_off_all()

    # Mock Kite client async methods so no network call is made
    async def _verify_connection() -> bool:
        orch.kite_client._connected = True
        orch.kite_client._access_token = "mock-token"
        return True

    async def _fetch_nse_instruments():
        return [
            {
                "instrument_token": 738561,
                "tradingsymbol": "TATASTEEL",
                "tick_size": 0.05,
                "lot_size": 1,
                "name": "Tata Steel",
            }
        ]

    async def _get_margin() -> float:
        return 75000.0

    async def _get_positions():
        return {"net": [{"tradingsymbol": "INFY", "product": "MIS", "quantity": 5, "average_price": 1500.0}]}

    async def _fetch_quotes(symbols):
        return {
            s: MarketQuote(
                symbol=s.split(":")[-1],
                instrument_token=738561,
                ltp=150.0,
                bid=149.95,
                ask=150.05,
                bid_qty=500,
                ask_qty=500,
                volume=1000000,
                is_synthetic=False,
            )
            for s in symbols
        }

    async def _start_ws(symbols=None):
        return True

    monkeypatch.setattr(orch.kite_client, "verify_connection", _verify_connection)
    monkeypatch.setattr(orch.kite_client, "fetch_nse_instruments", _fetch_nse_instruments)
    monkeypatch.setattr(orch.kite_client, "get_available_equity_margin", _get_margin)
    monkeypatch.setattr(orch.kite_client, "get_positions", _get_positions)
    monkeypatch.setattr(orch.kite_client, "fetch_quotes", _fetch_quotes)
    monkeypatch.setattr(orch, "start_kite_streaming", _start_ws)

    state = await orch.switch_mode(TradingMode.LIVE, confirm_live=True, passphrase="secret-live-pass")
    assert state["mode"] == "live"
    assert not any(q.is_synthetic for q in orch.market_hub.all_quotes())
    assert orch.portfolio.available_capital == 75000.0
    assert len(orch.portfolio.closed_trades) == 0  # paper history isolated from live ledger

    # Verify mismatch with broker MIS INFY position was detected & logged
    rec = await orch.reconcile_live_state()
    assert rec["reconciled"] is False
    assert any(m["symbol"] == "INFY" and m["broker_qty"] == 5 for m in rec["mismatches"])
    assert any(ev.event_type == "POSITION_MISMATCH" for ev in orch.risk_engine.recent_events)


def test_api_broker_reconcile_endpoint(tmp_path: Path, monkeypatch) -> None:
    db_file = tmp_path / "test_reconcile_api.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file.as_posix()}")
    monkeypatch.setenv("SYNC_DATABASE_URL", f"sqlite:///{db_file.as_posix()}")
    get_settings.cache_clear()

    async def _empty_positions():
        return {"net": []}

    with TestClient(app) as client:
        app.state.orchestrator.kite_client._connected = True
        app.state.orchestrator.kite_client._access_token = "mock-token"
        monkeypatch.setattr(app.state.orchestrator.kite_client, "get_positions", _empty_positions)
        resp = client.post("/api/v1/broker/reconcile")
        assert resp.status_code == 200
        data = resp.json()
        assert data["reconciled"] is True
        assert data["mismatches"] == []


def test_is_nse_market_hours_ist_boundaries() -> None:
    from datetime import datetime, timezone
    from app.core.types import IST, is_nse_market_hours

    # Monday 2026-12-14
    assert is_nse_market_hours(datetime(2026, 12, 14, 9, 14, tzinfo=IST).astimezone(timezone.utc)) is False
    assert is_nse_market_hours(datetime(2026, 12, 14, 9, 15, tzinfo=IST).astimezone(timezone.utc)) is True
    assert is_nse_market_hours(datetime(2026, 12, 14, 12, 30, tzinfo=IST).astimezone(timezone.utc)) is True
    assert is_nse_market_hours(datetime(2026, 12, 14, 15, 30, tzinfo=IST).astimezone(timezone.utc)) is True
    assert is_nse_market_hours(datetime(2026, 12, 14, 15, 31, tzinfo=IST).astimezone(timezone.utc)) is False
    # Sunday 2026-12-13 at 11:00 IST -> False
    assert is_nse_market_hours(datetime(2026, 12, 13, 11, 0, tzinfo=IST).astimezone(timezone.utc)) is False


@pytest.mark.asyncio
async def test_public_live_nse_feed_parses_live_and_rejects_holiday() -> None:
    from datetime import datetime, timedelta, timezone
    import httpx
    from app.broker.public_live_feed import PublicLiveNSEFeed
    from app.broker.simulator_feed import DEFAULT_NSE_UNIVERSE
    from app.core.types import IST

    now_ist = datetime(2026, 12, 14, 10, 45, 0, tzinfo=IST)
    now_utc = now_ist.astimezone(timezone.utc)
    stale_epoch = int((now_utc - timedelta(days=2)).timestamp())
    live_epoch = int((now_utc - timedelta(seconds=10)).timestamp())

    def _handler(request: httpx.Request) -> httpx.Response:
        if "TATASTEEL" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "chart": {
                        "result": [
                            {
                                "meta": {
                                    "regularMarketPrice": 161.95,
                                    "chartPreviousClose": 161.30,
                                    "regularMarketDayHigh": 162.90,
                                    "regularMarketDayLow": 161.10,
                                    "regularMarketVolume": 5999000,
                                    "regularMarketTime": live_epoch,
                                },
                                "indicators": {
                                    "quote": [
                                        {
                                            "open": [161.20, 161.80],
                                            "high": [161.90, 162.10],
                                            "low": [161.10, 161.75],
                                            "close": [161.80, 161.95],
                                            "volume": [120000, 95000],
                                        }
                                    ]
                                },
                            }
                        ]
                    }
                },
            )
        # Return prior-session stale timestamp for other tickers
        return httpx.Response(
            200,
            json={
                "chart": {
                    "result": [
                        {
                            "meta": {
                                "regularMarketPrice": 100.0,
                                "regularMarketTime": stale_epoch,
                            }
                        }
                    ]
                }
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as mock_client:
        feed = PublicLiveNSEFeed(DEFAULT_NSE_UNIVERSE, client=mock_client)
        quotes = await feed.fetch_live_quotes(now_utc=now_utc)
        assert len(quotes) == 1
        q = quotes[0]
        assert q.symbol == "TATASTEEL"
        assert q.ltp == 161.95
        assert q.is_synthetic is False
        assert q.best_bid <= q.ltp <= q.best_ask
        assert q.best_bid < q.best_ask
        assert len(q.bids) == 5 and len(q.asks) == 5


@pytest.mark.asyncio
async def test_paper_mode_uses_live_data_only_in_market_hours(tmp_path: Path, monkeypatch) -> None:
    import app.core.orchestrator as orch_mod
    from app.core.orchestrator import TradingOrchestrator
    from app.core.types import DepthLevel, MarketQuote, TradingMode

    db_file = tmp_path / "test_paper_live_hours.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file.as_posix()}")
    monkeypatch.setenv("SYNC_DATABASE_URL", f"sqlite:///{db_file.as_posix()}")
    get_settings.cache_clear()

    orch = TradingOrchestrator(get_settings())
    assert orch.mode == TradingMode.PAPER

    # 1. Market OPEN + Kite Disconnected -> Paper uses NSE_PUBLIC_LIVE
    monkeypatch.setattr(orch_mod, "is_nse_market_hours", lambda now_utc=None: True)

    async def _public_quotes(extra_symbols=None, now_utc=None):
        return [
            MarketQuote(
                instrument_token=738561,
                symbol="TATASTEEL",
                ltp=162.0,
                open=161.2,
                high=162.8,
                low=161.1,
                close=161.3,
                volume=16_000_000,
                bids=[DepthLevel(price=161.95, quantity=3000, orders=5)],
                asks=[DepthLevel(price=162.05, quantity=2800, orders=5)],
                is_synthetic=False,
            )
        ]

    monkeypatch.setattr(orch.public_live_feed, "fetch_live_quotes", _public_quotes)
    snap1 = await orch.step_cycle()
    assert snap1["system_status"]["feed_source"] == "NSE_PUBLIC_LIVE"
    assert snap1["system_status"]["nse_market_open"] is True
    assert not any(q.is_synthetic for q in orch.market_hub.all_quotes())

    # 2. Market OPEN + Kite Connected -> Paper upgrades automatically to ZERODHA_KITE
    orch.kite_client._connected = True
    orch.kite_client._access_token = "mock-token"

    async def _kite_quotes(symbols):
        return {
            "NSE:TATASTEEL": MarketQuote(
                instrument_token=738561,
                symbol="TATASTEEL",
                ltp=162.25,
                open=161.2,
                high=162.9,
                low=161.1,
                close=161.3,
                volume=16_500_000,
                bids=[DepthLevel(price=162.20, quantity=4000, orders=6)],
                asks=[DepthLevel(price=162.30, quantity=3500, orders=6)],
                is_synthetic=False,
            )
        }

    async def _noop_ws():
        return False

    monkeypatch.setattr(orch, "start_kite_streaming", _noop_ws)
    monkeypatch.setattr(orch.kite_client, "fetch_quotes", _kite_quotes)
    snap2 = await orch.step_cycle()
    assert snap2["system_status"]["feed_source"] == "ZERODHA_KITE"
    assert orch.market_hub.get_quote("TATASTEEL").ltp == 162.25

    # 3. Market CLOSED -> Paper reverts cleanly to NSE_SIMULATOR_FEED even when Kite is connected
    monkeypatch.setattr(orch_mod, "is_nse_market_hours", lambda now_utc=None: False)
    snap3 = await orch.step_cycle()
    assert snap3["system_status"]["feed_source"] == "NSE_SIMULATOR_FEED"
    assert snap3["system_status"]["nse_market_open"] is False
    assert snap3["system_status"]["engine_cycle_interval_sec"] == 0.01


def test_strategy_pure_spread_capture_rejects_momentum_and_narrowing_spreads() -> None:
    from datetime import timedelta

    from app.core.config import FeeAndProfitSettings
    from app.core.types import DepthLevel, MarketQuote, OrderSide, ProductType, SignalAction, utc_now
    from app.fees.calculator import NetProfitabilityCalculator
    from app.market_data.hub import MarketDataHub
    from app.scanner.engine import ScannedStock
    from app.strategies.engine import CompositeIntradayStrategy

    hub = MarketDataHub()
    strategy = CompositeIntradayStrategy(hub)
    fee_calc = NetProfitabilityCalculator(
        FeeAndProfitSettings(min_net_profit_inr=25.0, min_net_return_pct=0.08, profit_safety_margin_pct=15.0)
    )

    scanned = ScannedStock(
        symbol="BANKBARODA",
        instrument_token=2714625,
        sector="BANKING",
        ltp=300.0,
        best_bid=299.95,
        best_ask=300.05,
        spread=0.10,
        spread_pct=0.0333,
        volume=6_500_000,
        relative_volume=1.95,
        market_cap_cr=128600.0,
        avg_daily_turnover_cr=283.5,
        liquidity_score=92.0,
        intraday_volatility_pct=1.2,
        momentum_pct=0.45,
        top5_depth_value_inr=600_000.0,
        composite_rank_score=85.0,
        passed_filters=True,
    )

    # 1. Strong EMA/ORB/momentum breakout on tight 1-tick spread -> MUST HOLD (no directional/momentum entry)
    momentum_only_q = MarketQuote(
        instrument_token=2714625,
        symbol="BANKBARODA",
        ltp=304.90,
        close=298.90,
        average_price=301.80,
        volume=8_500_000,
        bids=[DepthLevel(price=304.85, quantity=2000, orders=5)],
        asks=[DepthLevel(price=304.90, quantity=2000, orders=5)],
        intraday_ret_1m_pct=0.07,
        intraday_ret_3m_pct=0.14,
        intraday_ret_5m_pct=0.22,
        ema_9=304.60,
        ema_21=303.90,
        rsi_14=58.0,
        atr_14_pct=0.16,
        orb_high=304.20,
        orb_low=300.10,
        bar_vol_ratio=1.85,
    )
    sig_mom = strategy.evaluate(momentum_only_q, scanned)
    assert sig_mom.action == SignalAction.HOLD

    # 2. Wide stable two-sided executable spread (₹0.70 / ~0.28% on ₹250 stock) -> passive limit entry + net-positive cost check
    t0 = utc_now()
    wide_q1 = MarketQuote(
        instrument_token=2714625,
        symbol="BANKBARODA",
        timestamp=t0,
        ltp=250.30,
        volume=5_000_000,
        bids=[DepthLevel(price=250.00, quantity=1800, orders=4)],
        asks=[DepthLevel(price=250.70, quantity=1500, orders=4)],
    )
    hub.ingest_quote(wide_q1)
    wide_q2 = MarketQuote(
        instrument_token=2714625,
        symbol="BANKBARODA",
        timestamp=t0 + timedelta(seconds=1),
        ltp=250.35,
        volume=5_005_000,
        bids=[DepthLevel(price=250.00, quantity=1800, orders=4)],
        asks=[DepthLevel(price=250.70, quantity=1500, orders=4)],
    )
    hub.ingest_quote(wide_q2)
    sig_spread = strategy.evaluate(wide_q2, scanned)
    assert sig_spread.action == SignalAction.BUY
    assert sig_spread.passive_only is True
    assert sig_spread.entry_price < wide_q2.best_ask  # Never crosses opposite BBO
    assert sig_spread.expected_exit_price > sig_spread.entry_price

    cost_eval = fee_calc.evaluate_trade(
        symbol="BANKBARODA",
        side=OrderSide.BUY,
        quantity=300,
        expected_entry_price=sig_spread.entry_price,
        expected_exit_price=sig_spread.expected_exit_price,
        quote=wide_q2,
        product=ProductType.MIS,
        passive_spread_capture=True,
    )
    assert cost_eval.eligible is True
    assert cost_eval.estimated_net_profit > 25.0

    # 3. Spread narrowing right after wide tick -> MUST reject entry
    narrowing_q = MarketQuote(
        instrument_token=2714625,
        symbol="BANKBARODA",
        timestamp=t0 + timedelta(seconds=2),
        ltp=250.35,
        volume=5_007_000,
        bids=[DepthLevel(price=250.15, quantity=1800, orders=4)],
        asks=[DepthLevel(price=250.55, quantity=1500, orders=4)],  # 0.40 < 0.70 * 0.85
    )
    hub.ingest_quote(narrowing_q)
    assert strategy.evaluate(narrowing_q, scanned).action == SignalAction.HOLD

    # 4. Adverse mid-price slide (-0.20%) even with wide spread -> MUST reject passive bid entry
    adverse_q = MarketQuote(
        instrument_token=2714625,
        symbol="BANKBARODA",
        timestamp=t0 + timedelta(seconds=3),
        ltp=249.60,
        volume=5_015_000,
        bids=[DepthLevel(price=249.25, quantity=1800, orders=4)],
        asks=[DepthLevel(price=249.95, quantity=1500, orders=4)],
    )
    hub.ingest_quote(adverse_q)
    assert strategy.evaluate(adverse_q, scanned).action == SignalAction.HOLD


def test_public_feed_computes_ema_rsi_atr_indicators() -> None:
    from app.broker.public_live_feed import PublicLiveNSEFeed

    closes = [100.0 + i * 0.25 for i in range(25)]
    bars = [(c + 0.15, c - 0.10, c) for c in closes]
    ema9 = PublicLiveNSEFeed._compute_ema(closes, 9)
    ema21 = PublicLiveNSEFeed._compute_ema(closes, 21)
    rsi = PublicLiveNSEFeed._compute_rsi(closes, 14)
    atr_pct = PublicLiveNSEFeed._compute_atr_pct(bars, closes[-1], 14)

    assert ema9 is not None and ema21 is not None and ema9 > ema21
    assert rsi is not None and rsi > 70.0
    assert atr_pct is not None and atr_pct > 0.10


@pytest.mark.asyncio
async def test_top_gainers_and_losers_discovery_and_scanner_priority() -> None:
    import httpx
    from app.broker.public_live_feed import PublicLiveNSEFeed
    from app.broker.simulator_feed import DEFAULT_NSE_UNIVERSE
    from app.core.config import ScannerSettings
    from app.core.types import DepthLevel, MarketQuote
    from app.market_data.hub import MarketDataHub
    from app.scanner.engine import NSEStockScanner

    def _handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "TATASTEEL" in url:
            meta = {"regularMarketPrice": 158.0, "chartPreviousClose": 150.0, "regularMarketVolume": 12_000_000}
        elif "SAIL" in url:
            meta = {"regularMarketPrice": 114.0, "chartPreviousClose": 120.0, "regularMarketVolume": 10_000_000}
        else:
            meta = {"regularMarketPrice": 200.0, "chartPreviousClose": 200.0, "regularMarketVolume": 1_000_000}
        return httpx.Response(200, json={"chart": {"result": [{"meta": meta}]}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as mock_client:
        feed = PublicLiveNSEFeed(DEFAULT_NSE_UNIVERSE, client=mock_client)
        movers = await feed.discover_top_movers()
        assert "TATASTEEL" in movers
        assert "SAIL" in movers
        watch = feed.select_watch_symbols()
        assert watch[:2] == ["TATASTEEL", "SAIL"]

    hub = MarketDataHub()
    scanner = NSEStockScanner(ScannerSettings(min_relative_volume=1.0), hub)
    scanner.register_universe(DEFAULT_NSE_UNIVERSE)

    q_gainer = MarketQuote(
        instrument_token=738561,
        symbol="TATASTEEL",
        ltp=158.0,
        close=150.0,
        volume=30_000_000,
        bids=[DepthLevel(price=157.95, quantity=4000, orders=5)],
        asks=[DepthLevel(price=158.00, quantity=4000, orders=5)],
    )
    q_flat = MarketQuote(
        instrument_token=1207553,
        symbol="GAIL",
        ltp=204.5,
        close=204.5,
        volume=10_000_000,
        bids=[DepthLevel(price=204.45, quantity=4000, orders=5)],
        asks=[DepthLevel(price=204.50, quantity=4000, orders=5)],
    )
    hub.ingest_quote(q_gainer)
    hub.ingest_quote(q_flat)
    _, evaluated = scanner.scan([q_gainer, q_flat])
    by_sym = {s.symbol: s for s in evaluated}
    assert by_sym["TATASTEEL"].mover_tag == "TOP_GAINER"
    assert by_sym["TATASTEEL"].day_change_pct == 5.33
    assert by_sym["GAIL"].mover_tag == "NORMAL"
    assert by_sym["TATASTEEL"].composite_rank_score > by_sym["GAIL"].composite_rank_score


@pytest.mark.asyncio
async def test_paper_capital_topup_while_positions_open(tmp_path: Path, monkeypatch) -> None:
    from app.core.orchestrator import TradingOrchestrator
    from app.core.types import OrderSide

    db_file = tmp_path / "test_topup.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file.as_posix()}")
    monkeypatch.setenv("SYNC_DATABASE_URL", f"sqlite:///{db_file.as_posix()}")
    get_settings.cache_clear()

    orch = TradingOrchestrator(get_settings())
    orch.portfolio.open_position(
        symbol="BEL",
        instrument_token=3861249,
        sector="DEFENCE",
        mode="paper",
        side=OrderSide.BUY,
        quantity=50,
        entry_price=300.0,
        stop_loss=299.0,
        target_price=301.0,
    )
    # Deployed 15,000 -> available is 85,000
    assert orch.portfolio.available_capital == 85_000.0

    # Resetting with open positions must still block safely
    with pytest.raises(RuntimeError):
        await orch.set_paper_capital(starting_capital=1_000_000.0, reset_session=True)

    # Topping up / increasing paper capital (reset_session=False) succeeds and adds delta cleanly
    res = await orch.set_paper_capital(
        starting_capital=1_000_000.0,
        max_capital_deployed=800_000.0,
        max_capital_per_trade=250_000.0,
        reset_session=False,
    )
    assert res["starting_capital"] == 1_000_000.0
    assert res["available_capital"] == 985_000.0





def test_config_and_capital_persist_across_restart(tmp_path: Path, monkeypatch) -> None:
    db_file = tmp_path / "persist_test.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file.as_posix()}")
    monkeypatch.setenv("SYNC_DATABASE_URL", f"sqlite:///{db_file.as_posix()}")
    get_settings.cache_clear()

    with TestClient(app) as client:
        r_scan = client.put(
            "/api/v1/config/scanner",
            json={
                "min_price": 50.0,
                "max_price": 450.0,
                "min_market_cap_cr": 1200.0,
                "min_relative_volume": 1.8,
                "max_spread_pct": 0.35,
                "top_n_stocks": 12,
            },
        )
        assert r_scan.status_code == 200
        r_cap = client.put(
            "/api/v1/portfolio/paper-capital",
            json={
                "starting_capital": 500_000.0,
                "max_capital_deployed": 400_000.0,
                "max_capital_per_trade": 120_000.0,
                "max_concurrent_positions": 8,
                "max_trades_per_day": 150,
                "reset_session": True,
            },
        )
        assert r_cap.status_code == 200

    # Re-boot app on same DB -> persisted scanner filters and paper capital must reload
    with TestClient(app) as client2:
        cfg = client2.get("/api/v1/config").json()
        assert cfg["scanner"]["min_price"] == 50.0
        assert cfg["scanner"]["max_price"] == 450.0
        assert cfg["scanner"]["min_market_cap_cr"] == 1200.0
        assert cfg["scanner"]["top_n_stocks"] == 12

        dash = client2.get("/api/v1/dashboard").json()
        assert dash["system_status"]["available_capital"] == 500_000.0
        limits = dash["system_status"]["risk_status"]["limits"]
        assert limits["max_capital_per_trade"] == 120_000.0
        assert limits["max_trades_per_day"] == 150


def test_passive_liquidity_cap_and_slippage_alignment() -> None:
    from app.core.config import FeeAndProfitSettings
    from app.core.types import DepthLevel, MarketQuote, OrderSide, ProductType
    from app.fees.calculator import NetProfitabilityCalculator

    calc = NetProfitabilityCalculator(
        FeeAndProfitSettings(min_net_profit_inr=18.0, min_net_return_pct=0.08, max_slippage_pct=0.06)
    )
    q = MarketQuote(
        instrument_token=1,
        symbol="PARADEEP",
        ltp=150.25,
        bids=[DepthLevel(price=150.00 - i * 0.05, quantity=900 + i * 200) for i in range(5)],
        asks=[DepthLevel(price=150.50 + i * 0.05, quantity=900 + i * 200) for i in range(5)],
    )
    # Huge desired_qty (₹2,000,000 -> ~13,333 shares) must cap safely to L1/L5 liquidity & pass passive cost gate
    qty = calc.cap_quantity_to_liquidity(q, OrderSide.BUY, 13_333, passive_spread_capture=True)
    assert 0 < qty <= int(900 * 0.85)
    ev = calc.evaluate_trade(
        symbol="PARADEEP",
        side=OrderSide.BUY,
        quantity=qty,
        expected_entry_price=150.05,
        expected_exit_price=150.45,
        quote=q,
        product=ProductType.MIS,
        passive_spread_capture=True,
    )
    assert ev.eligible is True, f"Expected eligible passive spread trade, got {ev.rejection_reasons}"
