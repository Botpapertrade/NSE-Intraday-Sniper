import datetime as dt
import itertools
import json
import time as _time
from pathlib import Path
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import streamlit as st
from streamlit_autorefresh import st_autorefresh
import yfinance as yf

try:
    import appOTMATMITM as opt_mod
except ModuleNotFoundError:
    import importlib.util as _ilu
    _opt_path = Path(__file__).with_name("appOTMATMITM.py")
    if _opt_path.exists():
        _spec = _ilu.spec_from_file_location("appOTMATMITM", _opt_path)
        opt_mod = _ilu.module_from_spec(_spec)
        _spec.loader.exec_module(opt_mod)
    else:
        import types as _types

        opt_mod = _types.ModuleType("appOTMATMITM")

        def _fallback_load_state():
            return {
                "config": {
                    "spot_symbol": "NIFTY 50",
                    "option_side": "CE",
                    "trade_direction": "BUY",
                    "strike_step": 50,
                    "otm_offset_strikes": 2,
                    "itm_offset_strikes": 2,
                    "lot_size": 75,
                    "capital_inr": 200000.0,
                    "target_profit_pct": 3.0,
                    "max_loss_pct": 1.5,
                    "combo_weights": {"OTM": 0.25, "ATM": 0.35, "ITM": 0.40},
                },
                "daily_logs": [],
                "intraday_ticks": [],
            }

        def _fallback_run_backtest(start_date_str="2026-01-01", base_spot=24500.0, capital_inr=200000.0, **kwargs):
            return {
                "start_date": start_date_str,
                "end_date": dt.date.today().isoformat(),
                "total_trading_days": 0,
                "summary_rows": [
                    {"Strategy / Mode": "OTM", "Win Rate (%)": 0.0, "Total Net P&L (INR)": 0.0, "Profit % Since Start": 0.0, "Backtest Status": "STANDALONE FALLBACK"},
                    {"Strategy / Mode": "ATM", "Win Rate (%)": 0.0, "Total Net P&L (INR)": 0.0, "Profit % Since Start": 0.0, "Backtest Status": "STANDALONE FALLBACK"},
                    {"Strategy / Mode": "ITM", "Win Rate (%)": 0.0, "Total Net P&L (INR)": 0.0, "Profit % Since Start": 0.0, "Backtest Status": "STANDALONE FALLBACK"},
                ],
                "qualified_modes": [],
            }

        def _fallback_record_session(state, spot_price, session_label=None):
            today_str = dt.date.today().isoformat()
            rec = {
                "date": today_str,
                "status": "LOGGED",
                "entry_spot": spot_price,
                "exit_spot": spot_price,
                "combo_net_pnl": 0.0,
                "total_return_pct": 0.0,
                "notes": f"Standalone fallback EOD note @ {spot_price}",
            }
            state.setdefault("daily_logs", []).append(rec)
            return rec

        opt_mod.load_state = _fallback_load_state
        opt_mod.run_backtest_since_start = _fallback_run_backtest
        opt_mod.record_session_step = _fallback_record_session

IST = ZoneInfo("Asia/Kolkata")
EOD_CAPITAL_LOG_FILE = Path(__file__).with_name("eod_capital_10k_50k_100k_log.json")
AUTO_PAPER_FILE = Path(__file__).with_name("auto_paper_10k_50k_100k.json")
PASSED_COMBOS_FILE = Path(__file__).with_name("passed_combinations_by_capital.json")
CAPITAL_TIERS = [10000.0, 50000.0, 100000.0]

STRAT_NAMES_21 = [
    "Pullback to support (main)",
    "EMA 20 crossover",
    "Support & resistance bounce",
    "Breakout & retest",
    "RSI bounce",
    "VWAP reclaim",
    "MACD crossover",
    "Supertrend flip",
    "CCI momentum bounce",
    "Bollinger bounce",
    "Trend + momentum (Supertrend, EMA, RSI, CCI)",
    "Fibonacci golden pocket / OTE (0.5–0.79)",
    "Premium–discount (SMC)",
    "ORB — opening range breakout",
    "Opening deviation (9:20 close ± 0.4011%)",
    "Sniper: BOS + consolidation + liquidity sweep + FVG",
    "Candlestick reversal (engulfing / harami)",
    "NR7 breakout",
    "POI / order-block retest",
    "BOS / CHoCH retest",
    "Equal-high / equal-low liquidity sweep",
]

LIQUID_BASKET = [
    "RELIANCE.NS", "TCS.NS", "HDFCBANK.NS", "INFY.NS", "ICICIBANK.NS",
    "SBIN.NS", "ITC.NS", "LT.NS", "BHARTIARTL.NS", "AXISBANK.NS",
    "KOTAKBANK.NS", "HINDUNILVR.NS", "BAJFINANCE.NS", "MARUTI.NS",
    "SUNPHARMA.NS", "TATASTEEL.NS", "NTPC.NS", "POWERGRID.NS",
    "ONGC.NS", "COALINDIA.NS", "WIPRO.NS", "HCLTECH.NS",
    "ASIANPAINT.NS", "TITAN.NS", "ULTRACEMCO.NS", "JSWSTEEL.NS",
]


def get_market_session_info(now_ist: Optional[dt.datetime] = None) -> Dict[str, Any]:
    now = now_ist or dt.datetime.now(IST)
    is_weekday = now.weekday() < 5
    current_mins = now.hour * 60 + now.minute
    # NSE regular equity hours: 09:15 (555) to 15:30 (930) IST
    is_open = is_weekday and (555 <= current_mins <= 930)
    return {
        "now_str": now.strftime("%Y-%m-%d %H:%M:%S IST"),
        "is_open": is_open,
        "status_label": "🟢 LIVE MARKET (NSE Open)" if is_open else "🔴 MARKET CLOSED / USING LAST BAR",
    }


# ==============================================================================
# 1. PERSISTENCE HELPERS (EOD LOGS + AUTO PAPER LEDGER + PASSED COMBOS)
# ==============================================================================
def save_passed_combinations_by_heading(
    passed_map: Dict[str, List[str]],
    win_min: float,
    win_max: float,
    start_date: str,
) -> Dict[str, Any]:
    payload = {
        "updated_at_ist": dt.datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S"),
        "start_date": start_date,
        "win_rate_range": f"{win_min:.0f}%–{win_max:.0f}%",
        "10k_passed_combinations": passed_map.get("10k", []),
        "50k_passed_combinations": passed_map.get("50k", []),
        "100k_passed_combinations": passed_map.get("100k", []),
    }
    PASSED_COMBOS_FILE.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload


def load_passed_combinations_by_heading() -> Dict[str, Any]:
    if PASSED_COMBOS_FILE.exists():
        try:
            data = json.loads(PASSED_COMBOS_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {
        "updated_at_ist": None,
        "10k_passed_combinations": [],
        "50k_passed_combinations": [],
        "100k_passed_combinations": [],
    }


def load_capital_eod_logs() -> List[Dict[str, Any]]:
    if EOD_CAPITAL_LOG_FILE.exists():
        try:
            return json.loads(EOD_CAPITAL_LOG_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return []


def save_capital_eod_logs(logs: List[Dict[str, Any]]) -> None:
    EOD_CAPITAL_LOG_FILE.write_text(json.dumps(logs, indent=2), encoding="utf-8")


def default_paper_ledger() -> Dict[str, Any]:
    return {
        "tiers": {
            "10000": {
                "capital": 10000.0,
                "cash": 10000.0,
                "total_bought": 0.0,
                "total_sold": 0.0,
                "total_profit": 0.0,
                "total_loss": 0.0,
                "positions": [],
                "closed": [],
            },
            "50000": {
                "capital": 50000.0,
                "cash": 50000.0,
                "total_bought": 0.0,
                "total_sold": 0.0,
                "total_profit": 0.0,
                "total_loss": 0.0,
                "positions": [],
                "closed": [],
            },
            "100000": {
                "capital": 100000.0,
                "cash": 100000.0,
                "total_bought": 0.0,
                "total_sold": 0.0,
                "total_profit": 0.0,
                "total_loss": 0.0,
                "positions": [],
                "closed": [],
            },
        },
        "events": [],
    }


def normalize_tier_ledger(tier: Dict[str, Any], default_cap: float) -> Dict[str, Any]:
    tier.setdefault("capital", float(default_cap))
    tier.setdefault("cash", float(default_cap))
    tier.setdefault("positions", [])
    tier.setdefault("closed", [])

    bought_from_pos = sum(float(p.get("entry", 0.0)) * int(p.get("qty", 0)) for p in tier["positions"])
    bought_from_closed = sum(float(c.get("entry", 0.0)) * int(c.get("qty", 0)) for c in tier["closed"])
    sold_from_closed = sum(float(c.get("exit", 0.0)) * int(c.get("qty", 0)) for c in tier["closed"])
    profit_from_closed = sum(float(c.get("net_pnl", 0.0)) for c in tier["closed"] if float(c.get("net_pnl", 0.0)) > 0)
    loss_from_closed = sum(abs(float(c.get("net_pnl", 0.0))) for c in tier["closed"] if float(c.get("net_pnl", 0.0)) < 0)

    tier["total_bought"] = round(bought_from_pos + bought_from_closed, 2)
    tier["total_sold"] = round(sold_from_closed, 2)
    tier["total_profit"] = round(profit_from_closed, 2)
    tier["total_loss"] = round(loss_from_closed, 2)
    return tier


def load_paper_ledger() -> Dict[str, Any]:
    base = default_paper_ledger()
    if AUTO_PAPER_FILE.exists():
        try:
            data = json.loads(AUTO_PAPER_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict) and "tiers" in data:
                for cap_val in CAPITAL_TIERS:
                    k = str(int(cap_val))
                    if k in data["tiers"]:
                        base["tiers"][k] = normalize_tier_ledger(data["tiers"][k], cap_val)
                base["events"] = data.get("events", [])
                return base
        except Exception:
            pass
    return base


def save_paper_ledger(ledger: Dict[str, Any]) -> None:
    for cap_val in CAPITAL_TIERS:
        k = str(int(cap_val))
        if k in ledger.get("tiers", {}):
            normalize_tier_ledger(ledger["tiers"][k], cap_val)
    AUTO_PAPER_FILE.write_text(json.dumps(ledger, indent=2), encoding="utf-8")


def summarize_tier_accounts(tier: Dict[str, Any]) -> Dict[str, float]:
    cash = float(tier.get("cash", 0.0))
    total_bought = float(tier.get("total_bought", 0.0))
    total_sold = float(tier.get("total_sold", 0.0))
    total_profit = float(tier.get("total_profit", 0.0))
    total_loss = float(tier.get("total_loss", 0.0))
    realized_pnl = round(total_profit - total_loss, 2)
    unrealized_pnl = round(
        sum(float(p.get("unrealized_pnl", 0.0)) for p in tier.get("positions", [])),
        2,
    )
    open_market_val = round(
        sum(float(p.get("last_px", p.get("entry", 0.0))) * int(p.get("qty", 0)) for p in tier.get("positions", [])),
        2,
    )
    total_equity = round(cash + open_market_val, 2)
    return {
        "cash": round(cash, 2),
        "total_bought": round(total_bought, 2),
        "total_sold": round(total_sold, 2),
        "total_profit": round(total_profit, 2),
        "total_loss": round(total_loss, 2),
        "realized_pnl": realized_pnl,
        "unrealized_pnl": unrealized_pnl,
        "total_equity": total_equity,
    }


# ==============================================================================
# 2. 21-STRATEGY COMBINATION ENGINE (SINGLES + PAIRS + TRIPLETS = 1,561)
# ==============================================================================
def generate_combinations(max_combo_size: int = 3) -> List[tuple]:
    combos: List[tuple] = []
    for r in range(1, max_combo_size + 1):
        combos.extend(itertools.combinations(range(len(STRAT_NAMES_21)), r))
    return combos


def add_indicators_21(df: pd.DataFrame) -> pd.DataFrame:
    d = df.copy()
    c = d["Close"]
    d["EMA20"] = c.ewm(span=20, adjust=False).mean()
    d["EMA50"] = c.ewm(span=50, adjust=False).mean()
    d["EMA200"] = c.ewm(span=200, adjust=False).mean()

    delta = c.diff()
    gain = delta.clip(lower=0).rolling(14).mean()
    loss = (-delta.clip(upper=0)).rolling(14).mean()
    d["RSI14"] = (100 - 100 / (1 + gain / loss.replace(0, np.nan))).where(loss != 0, 100.0)

    d["VolAvg20"] = d["Volume"].rolling(20).mean()
    tr = pd.concat(
        [d["High"] - d["Low"], (d["High"] - c.shift()).abs(), (d["Low"] - c.shift()).abs()],
        axis=1,
    ).max(axis=1)
    d["ATR14"] = tr.rolling(14).mean()

    ma, sd = c.rolling(20).mean(), c.rolling(20).std()
    d["BB_L"] = ma - 2 * sd

    macd = c.ewm(span=12, adjust=False).mean() - c.ewm(span=26, adjust=False).mean()
    d["MACD"] = macd
    d["MACD_S"] = macd.ewm(span=9, adjust=False).mean()

    tp = (d["High"] + d["Low"] + c) / 3
    mad = tp.rolling(20).apply(lambda x: np.abs(x - x.mean()).mean(), raw=True)
    d["CCI20"] = (tp - tp.rolling(20).mean()) / (0.015 * mad.replace(0, np.nan))
    d["VWAP20"] = (tp * d["Volume"]).rolling(20).sum() / d["Volume"].rolling(20).sum().replace(0, np.nan)
    return d


def compute_matrix_21(d: pd.DataFrame) -> Dict[str, np.ndarray]:
    n = len(d)
    o = d["Open"].to_numpy(float)
    h = d["High"].to_numpy(float)
    l = d["Low"].to_numpy(float)
    c = d["Close"].to_numpy(float)
    v = d["Volume"].to_numpy(float)
    va = d["VolAvg20"].to_numpy(float)
    e20 = d["EMA20"].to_numpy(float)
    e50 = d["EMA50"].to_numpy(float)
    e200 = d["EMA200"].to_numpy(float)
    rsi = d["RSI14"].to_numpy(float)
    at = np.nan_to_num(d["ATR14"].to_numpy(float), nan=c * 0.01)
    bbl = d["BB_L"].to_numpy(float)
    macd = d["MACD"].to_numpy(float)
    macds = d["MACD_S"].to_numpy(float)
    cci = d["CCI20"].to_numpy(float)
    vw = d["VWAP20"].to_numpy(float)

    ok = np.arange(n) >= 20
    up = (e20 > e50) & (c > e50)
    green = c > o
    po, pc, ph, pl = np.roll(o, 1), np.roll(c, 1), np.roll(h, 1), np.roll(l, 1)
    rng = np.maximum(h - l, 1e-9)
    body = np.abs(c - o)

    bull_engulf = ok & green & (pc < po) & (c >= po) & (o <= pc)
    bull_harami = ok & green & (pc < po) & (o > pc) & (c < po) & (body < np.abs(po - pc))
    hammer = ok & green & ((np.minimum(o, c) - l) >= 2 * np.maximum(body, 0.1 * rng))
    bull_confirm = bull_engulf | hammer | (ok & green & (c > ph))

    low3 = pd.Series(l).rolling(3, min_periods=1).min().to_numpy()
    low5 = pd.Series(l).rolling(5, min_periods=1).min().to_numpy()
    hh20 = pd.Series(h).shift(1).rolling(20, min_periods=5).max().to_numpy()
    ll20 = pd.Series(l).shift(1).rolling(20, min_periods=5).min().to_numpy()
    hh40 = pd.Series(h).rolling(40, min_periods=10).max().to_numpy()
    ll40 = pd.Series(l).rolling(40, min_periods=10).min().to_numpy()
    nr7 = ok & ((h - l) <= pd.Series(h - l).rolling(7).min().to_numpy() + 1e-12)
    nr7_prev = np.roll(nr7, 1) & ok

    entries = np.zeros((21, n), dtype=bool)
    stops = np.zeros((21, n), dtype=float)
    targets = np.zeros((21, n), dtype=float)

    entries[0] = ok & up & (l <= e20 * 1.005) & bull_confirm
    stops[0] = low3 - 0.25 * at

    entries[1] = ok & (e20 > e50) & (c > e20) & (pc <= np.roll(e20, 1)) & green
    stops[1] = low5 - 0.25 * at

    entries[2] = ok & (c > e50) & (l <= ll20 * 1.01) & bull_confirm
    stops[2] = low3 - 0.25 * at

    entries[3] = ok & (c > e50) & (c > hh20) & (v > va) & bull_confirm
    stops[3] = low3 - 0.25 * at

    rmin = pd.Series(rsi).shift(1).rolling(5).min().to_numpy()
    entries[4] = ok & up & (rmin < 40) & (rsi > 40) & (rsi > np.roll(rsi, 1)) & green
    stops[4] = low5 - 0.25 * at

    entries[5] = ok & (e20 > e50) & (l < vw) & (c > vw) & green
    stops[5] = low3 - 0.25 * at

    entries[6] = ok & (e20 > e50) & (macd > macds) & (np.roll(macd, 1) <= np.roll(macds, 1)) & (c > e20)
    stops[6] = low5 - 0.25 * at

    st_band = (h + l) / 2 - 2.5 * at
    entries[7] = ok & (c > e50) & (c > np.roll(st_band, 1)) & (pc <= np.roll(st_band, 2)) & green
    stops[7] = st_band

    entries[8] = ok & up & (np.roll(cci, 1) <= -100) & (cci > -100) & green
    stops[8] = low5 - 0.25 * at

    entries[9] = ok & (e20 > e50) & (l <= bbl) & (c > bbl) & green
    stops[9] = low3 - 0.25 * at

    entries[10] = ok & up & (rsi >= 50) & (rsi <= 68) & (cci > 0) & (np.roll(cci, 1) <= 0) & green
    stops[10] = low5 - 0.2 * at

    leg_r = np.maximum(hh40 - ll40, 1e-9)
    fib_zone = (l <= hh40 - 0.50 * leg_r) & (c >= hh40 - 0.79 * leg_r)
    entries[11] = ok & (c > e200) & fib_zone & bull_confirm
    stops[11] = ll40 - 0.25 * at

    eq = (hh40 + ll40) / 2
    entries[12] = ok & (e20 > e50) & (c < eq) & bull_confirm
    stops[12] = low5 - 0.25 * at

    entries[13] = ok & up & (c > ph) & (v > 1.2 * va) & green
    stops[13] = (h + l) / 2 - 0.5 * at

    entries[14] = ok & up & (c > o * 1.004011) & (c > vw) & green
    stops[14] = o

    consol = (pd.Series(h).shift(1).rolling(10).max().to_numpy() - pd.Series(l).shift(1).rolling(10).min().to_numpy()) < 3.5 * at
    sweep = (l < ll20) & (c > ll20)
    entries[15] = ok & consol & sweep & bull_confirm
    stops[15] = l - 0.15 * at

    entries[16] = ok & (bull_engulf | bull_harami) & (c < (hh40 + ll40) / 2) & (c > e200)
    stops[16] = np.minimum(l, pl) - 0.25 * at

    entries[17] = nr7_prev & (c > ph) & green & (c > e50)
    stops[17] = pl - 0.1 * at

    entries[18] = ok & up & (l <= e20) & (c > e20) & bull_confirm
    stops[18] = low3 - 0.25 * at

    entries[19] = ok & (c > e50) & (c > hh20) & bull_confirm
    stops[19] = low3 - 0.25 * at

    entries[20] = ok & (c > e50) & (l < ll20 - 0.1 * at) & (c > ll20) & bull_confirm
    stops[20] = np.minimum(l, ll20) - 0.15 * at

    for k in range(21):
        risk = np.maximum(c - stops[k], c * 0.004)
        stops[k] = c - risk
        targets[k] = c + 2.0 * risk

    return {"entries": entries, "stops": stops, "targets": targets}


def calc_roundtrip_charges(buy_px: float, sell_px: float, qty: int) -> float:
    b_val = buy_px * qty
    s_val = sell_px * qty
    brk = min(20.0, max(2.0, b_val * 0.001)) + min(20.0, max(2.0, s_val * 0.001))
    stt_stamp = (b_val + s_val) * 0.001 + b_val * 0.00015
    dp_gst = 21.83 + 0.18 * brk
    return round(brk + stt_stamp + dp_gst, 2)


def simulate_rupee_pnl(
    d: pd.DataFrame,
    entry_arr: np.ndarray,
    stop_arr: np.ndarray,
    target_arr: np.ndarray,
    capital_inr: float,
    max_hold: int = 15,
) -> List[float]:
    o = d["Open"].to_numpy(float)
    h = d["High"].to_numpy(float)
    l = d["Low"].to_numpy(float)
    c = d["Close"].to_numpy(float)
    n = len(d)
    pnls: List[float] = []
    i = 0
    while i < n - 1:
        if not entry_arr[i]:
            i += 1
            continue
        ep = o[i + 1]
        st_p = stop_arr[i]
        tg_p = target_arr[i]
        qty = int(capital_inr // max(ep, 1e-6))
        if qty < 1 or not (np.isfinite(st_p) and np.isfinite(tg_p) and st_p < ep < tg_p):
            i += 1
            continue

        j = i + 1
        xp = c[-1]
        while j < n:
            if l[j] <= st_p:
                xp = min(o[j], st_p)
                break
            if h[j] >= tg_p:
                xp = max(o[j], tg_p)
                break
            if j - (i + 1) >= max_hold:
                xp = c[j]
                break
            j += 1

        gross_inr = (xp - ep) * qty
        fee_inr = calc_roundtrip_charges(ep, xp, qty)
        pnls.append(round(gross_inr - fee_inr, 2))
        i = max(j, i + 1)
    return pnls


@st.cache_data(ttl=3600, show_spinner=False)
def download_stock_matrices(start_date: str = "2008-01-01") -> List[tuple]:
    # Uses the full liquid NSE basket (not restricted to a tiny fixed subset)
    raw = yf.download(
        LIQUID_BASKET,
        start=start_date,
        interval="1d",
        auto_adjust=True,
        progress=False,
        group_by="ticker",
    )
    out = []
    for tk in LIQUID_BASKET:
        try:
            df_t = raw[tk].dropna(subset=["Close"]) if isinstance(raw.columns, pd.MultiIndex) else raw.dropna(subset=["Close"])
            if len(df_t) < 250:
                continue
            df_t = add_indicators_21(df_t)
            out.append((tk, df_t, compute_matrix_21(df_t)))
        except Exception:
            continue
    return out


def run_capital_tier_backtest(
    stock_matrices: List[tuple],
    max_combo_size: int = 2,
    capital_inr: float = 10000.0,
    min_win_rate: float = 40.0,
    max_win_rate: float = 100.0,
    min_trades: int = 8,
) -> pd.DataFrame:
    combos = generate_combinations(max_combo_size=max_combo_size)
    rows: List[Dict[str, Any]] = []

    for combo in combos:
        all_pnls: List[float] = []
        for _, df_t, mat in stock_matrices:
            comb_entry = np.logical_and.reduce([mat["entries"][idx] for idx in combo])
            if not comb_entry.any():
                continue
            comb_stop = np.max([mat["stops"][idx] for idx in combo], axis=0)
            comb_target = np.min([mat["targets"][idx] for idx in combo], axis=0)
            all_pnls.extend(simulate_rupee_pnl(df_t, comb_entry, comb_stop, comb_target, capital_inr=capital_inr))

        n_tr = len(all_pnls)
        combo_label = " + ".join(STRAT_NAMES_21[i] for i in combo)
        if n_tr == 0:
            rows.append({
                "Combo IDs": list(combo),
                "Capital": f"₹{int(capital_inr):,}",
                "Size": len(combo),
                "Strategy / Combination": combo_label,
                "Trades": 0,
                "Win Rate %": 0.0,
                "Profit Factor": 0.0,
                "Net P&L ₹": 0.0,
                "Return %": 0.0,
                "EOD Status": "FAIL ❌",
            })
            continue

        arr = np.array(all_pnls, dtype=float)
        wins = arr[arr > 0]
        losses = -arr[arr < 0]
        win_rate = float((arr > 0).mean() * 100.0)
        pf = float(wins.sum() / losses.sum()) if losses.sum() > 0 else 99.0
        net_pnl = float(arr.sum())
        ret_pct = float(net_pnl / max(capital_inr, 1.0) * 100.0)

        in_win_band = (min_win_rate <= win_rate <= max_win_rate)
        passed = (n_tr >= min_trades) and (net_pnl > 0) and in_win_band

        rows.append({
            "Combo IDs": list(combo),
            "Capital": f"₹{int(capital_inr):,}",
            "Size": len(combo),
            "Strategy / Combination": combo_label,
            "Trades": n_tr,
            "Win Rate %": round(win_rate, 1),
            "Profit Factor": round(pf, 2),
            "Net P&L ₹": round(net_pnl, 2),
            "Return %": round(ret_pct, 2),
            "EOD Status": "PASS ✅" if passed else "FAIL ❌",
        })

    df_out = pd.DataFrame(rows)
    if not df_out.empty:
        df_out = df_out.sort_values(
            ["EOD Status", "Win Rate %", "Net P&L ₹"],
            ascending=[False, False, False],
        )
    return df_out


# ==============================================================================
# 3. AUTOMATED BUY & SELL EXECUTION ENGINE (RUPEES-DRIVEN + STRATEGY ROTATION)
# ==============================================================================
def close_position_in_tier(
    ledger: Dict[str, Any],
    cap_val: float,
    pos_index: int,
    exit_px: float,
    reason: str,
    now_str: str,
) -> Optional[str]:
    tier_key = str(int(cap_val))
    tier = ledger["tiers"][tier_key]
    if pos_index < 0 or pos_index >= len(tier["positions"]):
        return None
    pos = tier["positions"].pop(pos_index)
    qty = int(pos["qty"])
    fees = calc_roundtrip_charges(float(pos["entry"]), float(exit_px), qty)
    net_pnl = round((float(exit_px) - float(pos["entry"])) * qty - fees, 2)
    tier["cash"] = round(float(tier["cash"]) + float(exit_px) * qty - fees, 2)
    if net_pnl >= 0:
        tier["total_profit"] = round(float(tier.get("total_profit", 0.0)) + net_pnl, 2)
    else:
        tier["total_loss"] = round(float(tier.get("total_loss", 0.0)) + abs(net_pnl), 2)
    tier["total_sold"] = round(float(tier.get("total_sold", 0.0)) + float(exit_px) * qty, 2)

    closed_item = {
        **pos,
        "exit": round(float(exit_px), 2),
        "exit_time": now_str,
        "net_pnl": net_pnl,
        "reason": reason,
    }
    tier["closed"].append(closed_item)
    msg = f"[{tier_key}] {reason}: {pos['ticker']} x{qty} @ ₹{exit_px:,.2f} | Net P&L ₹{net_pnl:+,.2f}"
    ledger["events"].insert(0, {"time": now_str, "tier": f"₹{int(cap_val):,}", "action": msg})
    return msg


def run_auto_buy_sell_cycle(
    ledger: Dict[str, Any],
    stock_matrices: List[tuple],
    pass_tables: Dict[float, pd.DataFrame],
    rotate_underperforming: bool = True,
) -> List[str]:
    """
    1. Auto-SELL open positions if latest price hits Stop-Loss, Target, 15-day hold limit,
       or if its strategy dropped out of the PASS ✅ list (strategy rotation when a strategy stops working).
    2. Auto-BUY whenever rupees/cash are available across the broader stock basket using ONLY
       strategies/combinations that PASSED (`PASS ✅`), rotating to other stocks/strategies rather than
       repeating a single failing stock/strategy.
    """
    now_str = dt.datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")
    actions: List[str] = []

    latest_bars: Dict[str, Dict[str, float]] = {}
    for tk, df_t, _ in stock_matrices:
        last_row = df_t.iloc[-1]
        latest_bars[tk] = {
            "open": float(last_row["Open"]),
            "high": float(last_row["High"]),
            "low": float(last_row["Low"]),
            "close": float(last_row["Close"]),
            "date": str(df_t.index[-1])[:10],
        }

    for cap_val in CAPITAL_TIERS:
        tier_key = str(int(cap_val))
        tier = normalize_tier_ledger(ledger["tiers"][tier_key], cap_val)

        tdf = pass_tables.get(cap_val, pd.DataFrame())
        passed_df = (
            tdf[tdf["EOD Status"].str.startswith("PASS")].sort_values(
                ["Win Rate %", "Net P&L ₹"], ascending=[False, False]
            )
            if not tdf.empty
            else pd.DataFrame()
        )
        passed_names = set(passed_df["Strategy / Combination"].tolist()) if not passed_df.empty else set()

        # --- STEP A: AUTO-SELL CHECK (SL / TARGET / TIME / STRATEGY ROTATION) ---
        kept_positions = []
        for pos in tier["positions"]:
            bar = latest_bars.get(pos["ticker"])
            if not bar:
                kept_positions.append(pos)
                continue

            exit_px: Optional[float] = None
            exit_reason: Optional[str] = None
            if bar["low"] <= pos["stop"]:
                exit_px = min(bar["open"], pos["stop"])
                exit_reason = "AUTO SELL (Stop-Loss)"
            elif bar["high"] >= pos["target"]:
                exit_px = max(bar["open"], pos["target"])
                exit_reason = "AUTO SELL (Target Hit)"
            elif pos.get("bars_held", 0) >= 15:
                exit_px = bar["close"]
                exit_reason = "AUTO SELL (Time Exit)"
            elif rotate_underperforming and pos.get("strategy") and pos.get("strategy") not in passed_names:
                exit_px = bar["close"]
                exit_reason = "AUTO SELL (Strategy Rotated Out)"

            if exit_px is not None and exit_reason is not None:
                qty = int(pos["qty"])
                fees = calc_roundtrip_charges(float(pos["entry"]), float(exit_px), qty)
                net_pnl = round((float(exit_px) - float(pos["entry"])) * qty - fees, 2)
                tier["cash"] = round(float(tier["cash"]) + float(exit_px) * qty - fees, 2)
                if net_pnl >= 0:
                    tier["total_profit"] = round(float(tier.get("total_profit", 0.0)) + net_pnl, 2)
                else:
                    tier["total_loss"] = round(float(tier.get("total_loss", 0.0)) + abs(net_pnl), 2)
                tier["total_sold"] = round(float(tier.get("total_sold", 0.0)) + float(exit_px) * qty, 2)

                closed_item = {
                    **pos,
                    "exit": round(float(exit_px), 2),
                    "exit_time": now_str,
                    "net_pnl": net_pnl,
                    "reason": exit_reason,
                }
                tier["closed"].append(closed_item)
                msg = f"[{tier_key}] {exit_reason}: {pos['ticker']} x{qty} @ ₹{exit_px:,.2f} | Net P&L ₹{net_pnl:+,.2f}"
                actions.append(msg)
                ledger["events"].insert(0, {"time": now_str, "tier": f"₹{int(cap_val):,}", "action": msg})
            else:
                cur_px = float(bar["close"])
                qty_now = int(pos.get("qty", 0))
                ent_px = float(pos.get("entry", cur_px))
                pos["last_px"] = round(cur_px, 2)
                pos["unrealized_pnl"] = round((cur_px - ent_px) * qty_now, 2)
                pos["bars_held"] = int(pos.get("bars_held", 0)) + 1
                kept_positions.append(pos)

        tier["positions"] = kept_positions

        # --- STEP B: RUPEES-DRIVEN AUTO-BUY FROM PASS ✅ LIST ---
        if passed_df.empty or float(tier["cash"]) <= 0:
            continue

        held_tickers = {p["ticker"] for p in tier["positions"]}
        used_strategies_now = {p.get("strategy") for p in tier["positions"]}
        losing_tickers = {
            c.get("ticker")
            for c in tier["closed"][-12:]
            if float(c.get("net_pnl", 0.0)) < 0
        }

        # First pass: prioritize fresh stocks & fresh passed strategies when cash is available
        for _, cand_row in passed_df.iterrows():
            if float(tier["cash"]) < 10.0:
                break
            combo_ids = cand_row["Combo IDs"]
            combo_name = cand_row["Strategy / Combination"]
            win_rt = cand_row["Win Rate %"]

            if combo_name in used_strategies_now and len(passed_df) > 1:
                continue

            # Order candidate stocks so stocks with recent losses or already held are deprioritized
            ordered_stocks = sorted(
                stock_matrices,
                key=lambda item: (1 if item[0] in held_tickers else 0, 1 if item[0] in losing_tickers else 0),
            )

            for tk, df_t, mat in ordered_stocks:
                if float(tier["cash"]) < 10.0:
                    break
                if tk in held_tickers:
                    continue
                sig_now = all(bool(mat["entries"][idx][-1]) for idx in combo_ids)
                if not sig_now:
                    continue

                ep = float(df_t["Close"].iloc[-1])
                st_p = float(max(mat["stops"][idx][-1] for idx in combo_ids))
                tg_p = float(min(mat["targets"][idx][-1] for idx in combo_ids))
                if not (np.isfinite(st_p) and np.isfinite(tg_p) and st_p < ep < tg_p):
                    continue

                # Allocate up to 50% of remaining rupees per new position so funds stay active across signals
                alloc_budget = max(float(tier["cash"]) * 0.5, min(float(tier["cash"]), cap_val / 3.0))
                alloc_budget = min(float(tier["cash"]), alloc_budget)
                qty = int(alloc_budget // ep)
                if qty < 1:
                    qty = int(float(tier["cash"]) // ep)
                if qty < 1:
                    continue

                buy_cost = round(ep * qty, 2)
                tier["cash"] = round(float(tier["cash"]) - buy_cost, 2)
                tier["total_bought"] = round(float(tier.get("total_bought", 0.0)) + buy_cost, 2)

                pos_item = {
                    "ticker": tk,
                    "strategy": combo_name,
                    "win_rate_pct": win_rt,
                    "qty": qty,
                    "entry": round(ep, 2),
                    "last_px": round(ep, 2),
                    "unrealized_pnl": 0.0,
                    "stop": round(st_p, 2),
                    "target": round(tg_p, 2),
                    "entry_time": now_str,
                    "bars_held": 0,
                }
                tier["positions"].append(pos_item)
                held_tickers.add(tk)
                used_strategies_now.add(combo_name)

                msg = (
                    f"[{tier_key}] AUTO BUY: {tk} x{qty} @ ₹{ep:,.2f} (Spent ₹{buy_cost:,.2f}, Cash Left ₹{tier['cash']:,.2f}) "
                    f"| SL ₹{st_p:,.2f} | TGT ₹{tg_p:,.2f} | {combo_name} (Win {win_rt}%)"
                )
                actions.append(msg)
                ledger["events"].insert(0, {"time": now_str, "tier": f"₹{int(cap_val):,}", "action": msg})

    ledger["events"] = ledger["events"][:250]
    save_paper_ledger(ledger)
    return actions


# ==============================================================================
# 4. STREAMLIT UI (WIN-RATE SLIDER + AUTO BUY/SELL + 10K/50K/100K ACCOUNTING)
# ==============================================================================
def main():
    st.set_page_config(
        page_title="Auto Buy/Sell (10k / 50k / 100k) + Win Rate Filter + OTM/ATM/ITM",
        page_icon="🤖",
        layout="wide",
    )

    if "ledger" not in st.session_state:
        st.session_state.ledger = load_paper_ledger()

    mkt = get_market_session_info()
    st.title("🤖 Automated Buy & Sell Engine (₹10k / ₹50k / ₹100k) — Full Cash, Profit/Loss & PASS-Only Trading")
    st.caption(
        f"{mkt['status_label']} · {mkt['now_str']} · "
        "Trades ONLY strategies/combinations that PASSED (`PASS ✅`), uses available rupees across stocks, "
        "rotates away from failing strategies/stocks, and tracks Cash, Bought, Profit, and Loss."
    )

    c1, c2, c3, c4, c5 = st.columns([1, 1, 1.4, 1.1, 1.1])
    hide_col1 = c1.checkbox("🙈 Hide Column 1", value=False)
    hide_col2 = c2.checkbox("🙈 Hide Column 2", value=False)
    win_min, win_max = c3.slider(
        "🎯 Win Rate Range (Min % → Max %)",
        min_value=0.0,
        max_value=100.0,
        value=(45.0, 100.0),
        step=1.0,
    )
    start_date = c4.text_input("Backtest Start Date", value="2008-01-01")
    auto_trade_on = c5.toggle("🤖 Auto Buy & Sell ON", value=True)

    if auto_trade_on:
        st_autorefresh(interval=60 * 1000, key="auto_trade_tick")

    if hide_col1 and hide_col2:
        st.warning("Both columns are hidden. Uncheck at least one column.")
        return

    if not hide_col1 and not hide_col2:
        col1, col2 = st.columns([1.25, 0.95], gap="large")
    elif not hide_col1:
        col1, col2 = st.container(), None
    else:
        col1, col2 = None, st.container()

    if col1 is not None:
        with col1:
            st.header("1️⃣ 2008–Now Win-Rate Filter & Auto Buy/Sell (₹10k / ₹50k / ₹100k)")
            s1, s2, s3 = st.columns([1.2, 1, 1])
            max_sz = s1.selectbox(
                "Max Strategy Combinations",
                [1, 2, 3],
                index=1,
                format_func=lambda x: {1: "Singles (21)", 2: "Singles+Pairs (231)", 3: "Up to Triplets (1,561)"}[x],
            )
            min_trades = s2.number_input("Min Historical Trades", min_value=1, max_value=200, value=8, step=1)
            rotate_strat = s3.checkbox("🔄 Auto-Rotate Failing Strategy", value=True)

            b1, b2, b3 = st.columns(3)
            run_bt_btn = b1.button("🚀 Run 2008–Now Backtest", type="primary", use_container_width=True)
            run_auto_btn = b2.button("⚡ Execute Auto Buy/Sell Now", use_container_width=True)
            save_eod_btn = b3.button("📝 Save EOD Pass/Fail Snapshot", use_container_width=True)

            with st.spinner("Loading 2008–today market matrices across NSE basket..."):
                stock_matrices = download_stock_matrices(start_date=start_date)

            need_recompute = (
                run_bt_btn
                or "cap_tables" not in st.session_state
                or st.session_state.get("bt_params") != (start_date, max_sz, win_min, win_max, min_trades)
            )
            if need_recompute:
                with st.spinner("Evaluating ₹10k, ₹50k & ₹100k across Win Rate range..."):
                    st.session_state.cap_tables = {
                        cap: run_capital_tier_backtest(
                            stock_matrices=stock_matrices,
                            max_combo_size=max_sz,
                            capital_inr=cap,
                            min_win_rate=win_min,
                            max_win_rate=win_max,
                            min_trades=int(min_trades),
                        )
                        for cap in CAPITAL_TIERS
                    }
                    st.session_state.bt_params = (start_date, max_sz, win_min, win_max, min_trades)

            cap_tables: Dict[float, pd.DataFrame] = st.session_state.cap_tables

            if auto_trade_on or run_auto_btn:
                recent_actions = run_auto_buy_sell_cycle(
                    ledger=st.session_state.ledger,
                    stock_matrices=stock_matrices,
                    pass_tables=cap_tables,
                    rotate_underperforming=rotate_strat,
                )
                if recent_actions:
                    for act in recent_actions[:5]:
                        st.toast(act, icon="🤖")

            # Overall Cash, Bought, Profit & Loss Summary Across All Tiers
            agg_cash = 0.0
            agg_bought = 0.0
            agg_profit = 0.0
            agg_loss = 0.0
            for cap_v in CAPITAL_TIERS:
                acc_v = summarize_tier_accounts(st.session_state.ledger["tiers"][str(int(cap_v))])
                agg_cash += acc_v["cash"]
                agg_bought += acc_v["total_bought"]
                agg_profit += acc_v["total_profit"]
                agg_loss += acc_v["total_loss"]

            ov1, ov2, ov3, ov4 = st.columns(4)
            ov1.metric("💵 Total Cash Left", f"₹{agg_cash:,.2f}")
            ov2.metric("🛒 Total Bought", f"₹{agg_bought:,.2f}")
            ov3.metric("📈 Total Profit", f"₹{agg_profit:,.2f}")
            ov4.metric("📉 Total Loss", f"₹{agg_loss:,.2f}")

            tier_tabs = st.tabs([
                "💰 ₹10,000 (10k)",
                "💰 ₹50,000 (50k)",
                "💰 ₹1,00,000 (100k)",
                "🤖 Live Auto Buy/Sell Ledger",
                "📅 EOD Pass/Fail History",
            ])

            next_day_ready: Dict[str, List[str]] = {}
            for idx_t, cap_val in enumerate(CAPITAL_TIERS):
                with tier_tabs[idx_t]:
                    tdf = cap_tables[cap_val]
                    passed_df = tdf[tdf["EOD Status"].str.startswith("PASS")].drop(columns=["Combo IDs"], errors="ignore")
                    failed_df = tdf[tdf["EOD Status"].str.startswith("FAIL")].drop(columns=["Combo IDs"], errors="ignore")
                    next_day_ready[f"₹{int(cap_val):,}"] = passed_df["Strategy / Combination"].tolist()

                    tier_state = normalize_tier_ledger(st.session_state.ledger["tiers"][str(int(cap_val))], cap_val)
                    acc = summarize_tier_accounts(tier_state)

                    m1, m2, m3, m4, m5 = st.columns(5)
                    m1.metric("💵 Cash Left", f"₹{acc['cash']:,.2f}")
                    m2.metric("🛒 Bought", f"₹{acc['total_bought']:,.2f}")
                    m3.metric("📈 Profit", f"₹{acc['total_profit']:,.2f}")
                    m4.metric("📉 Loss", f"₹{acc['total_loss']:,.2f}")
                    m5.metric("🧾 Realized Net P&L", f"₹{acc['realized_pnl']:+,.2f}")

                    st.markdown(f"**✅ PASS List ({win_min:.0f}%–{win_max:.0f}% Win Rate) — Active for Auto Buy**")
                    if passed_df.empty:
                        st.info(f"No combinations passed for ₹{int(cap_val):,} in {win_min:.0f}%–{win_max:.0f}% win rate.")
                    else:
                        st.dataframe(passed_df, use_container_width=True, hide_index=True)

                    with st.expander(f"❌ FAIL List ({len(failed_df)})"):
                        st.dataframe(failed_df.head(200), use_container_width=True, hide_index=True)

            with tier_tabs[3]:
                ledger = st.session_state.ledger
                if st.button("🔄 Reset Auto Paper Wallets (10k / 50k / 100k)"):
                    st.session_state.ledger = default_paper_ledger()
                    save_paper_ledger(st.session_state.ledger)
                    st.rerun()

                for cap_val in CAPITAL_TIERS:
                    tk_key = str(int(cap_val))
                    ts = normalize_tier_ledger(ledger["tiers"][tk_key], cap_val)
                    acc = summarize_tier_accounts(ts)
                    st.subheader(
                        f"Wallet ₹{int(cap_val):,} — Cash ₹{acc['cash']:,.2f} | "
                        f"Bought ₹{acc['total_bought']:,.2f} | Profit ₹{acc['total_profit']:,.2f} | "
                        f"Loss ₹{acc['total_loss']:,.2f}"
                    )
                    if ts["positions"]:
                        st.markdown("**Open Auto-Bought Positions**")
                        st.dataframe(pd.DataFrame(ts["positions"]), use_container_width=True, hide_index=True)
                        for p_idx, p_row in enumerate(ts["positions"]):
                            c_btn_col, c_lbl_col = st.columns([1.2, 4.8])
                            close_px = float(p_row.get("last_px", p_row.get("entry", 0.0)))
                            if c_btn_col.button(
                                f"Close {p_row['ticker']} @ ₹{close_px:,.2f}",
                                key=f"close_{tk_key}_{p_idx}_{p_row['ticker']}",
                            ):
                                act_msg = close_position_in_tier(
                                    ledger=ledger,
                                    cap_val=cap_val,
                                    pos_index=p_idx,
                                    exit_px=close_px,
                                    reason="MANUAL CLOSE / SELL",
                                    now_str=dt.datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S"),
                                )
                                save_paper_ledger(ledger)
                                if act_msg:
                                    st.success(act_msg)
                                st.rerun()
                            c_lbl_col.caption(
                                f"Entry ₹{p_row['entry']} | Last ₹{close_px} | SL ₹{p_row['stop']} | "
                                f"TGT ₹{p_row['target']} | Unrealized ₹{float(p_row.get('unrealized_pnl', 0.0)):+,.2f}"
                            )
                    else:
                        st.caption("No open positions in this tier right now.")

                    if ts["closed"]:
                        st.markdown("**Closed Auto-Sold Trades**")
                        st.dataframe(pd.DataFrame(ts["closed"][::-1]), use_container_width=True, hide_index=True)

                if ledger.get("events"):
                    st.subheader("Recent Automated Execution Log")
                    st.dataframe(pd.DataFrame(ledger["events"][:60]), use_container_width=True, hide_index=True)

            if save_eod_btn:
                today_str = dt.datetime.now(IST).date().isoformat()
                logs = load_capital_eod_logs()
                record = {
                    "date": today_str,
                    "saved_at_ist": dt.datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S"),
                    "win_rate_band": f"{win_min:.0f}%–{win_max:.0f}%",
                    "pass_10k": next_day_ready.get("₹10,000", [])[:15],
                    "pass_50k": next_day_ready.get("₹50,000", [])[:15],
                    "pass_100k": next_day_ready.get("₹100,000", [])[:15],
                }
                logs = [x for x in logs if x["date"] != today_str] + [record]
                save_capital_eod_logs(logs)
                st.success(f"Saved EOD Pass/Fail Snapshot for {today_str}!")

            with tier_tabs[4]:
                saved_logs = load_capital_eod_logs()
                if not saved_logs:
                    st.caption("No EOD snapshots saved yet.")
                else:
                    st.dataframe(pd.DataFrame(saved_logs[::-1]), use_container_width=True, hide_index=True)

            # Separate Headings for 10k, 50k, and 100k Passed Combinations
            passed_by_tier = {
                "10k": cap_tables[10000.0][cap_tables[10000.0]["EOD Status"].str.startswith("PASS")]["Strategy / Combination"].tolist(),
                "50k": cap_tables[50000.0][cap_tables[50000.0]["EOD Status"].str.startswith("PASS")]["Strategy / Combination"].tolist(),
                "100k": cap_tables[100000.0][cap_tables[100000.0]["EOD Status"].str.startswith("PASS")]["Strategy / Combination"].tolist(),
            }
            saved_headings = save_passed_combinations_by_heading(
                passed_map=passed_by_tier,
                win_min=win_min,
                win_max=win_max,
                start_date=start_date,
            )

            st.divider()
            st.subheader("📌 Saved Passed Combinations by Capital Heading (Auto-Trading Active on PASS Only)")
            h1, h2, h3 = st.columns(3)
            with h1:
                st.markdown("### 10k — Passed Combinations")
                if saved_headings["10k_passed_combinations"]:
                    for idx_c, cname in enumerate(saved_headings["10k_passed_combinations"], 1):
                        st.markdown(f"{idx_c}. {cname}")
                else:
                    st.caption("No combinations passed for 10k under current filter.")
            with h2:
                st.markdown("### 50k — Passed Combinations")
                if saved_headings["50k_passed_combinations"]:
                    for idx_c, cname in enumerate(saved_headings["50k_passed_combinations"], 1):
                        st.markdown(f"{idx_c}. {cname}")
                else:
                    st.caption("No combinations passed for 50k under current filter.")
            with h3:
                st.markdown("### 100k — Passed Combinations")
                if saved_headings["100k_passed_combinations"]:
                    for idx_c, cname in enumerate(saved_headings["100k_passed_combinations"], 1):
                        st.markdown(f"{idx_c}. {cname}")
                else:
                    st.caption("No combinations passed for 100k under current filter.")

    if col2 is not None:
        with col2:
            st.header("2️⃣ OTM / ATM / ITM Options & EOD Logger")
            if "opt_state" not in st.session_state:
                st.session_state.opt_state = opt_mod.load_state()
            ostate = st.session_state.opt_state
            ocfg = ostate["config"]

            spot_val = st.number_input("Spot Price", 100.0, 500000.0, 24500.0, 10.0)
            obt = opt_mod.run_backtest_since_start(
                start_date_str=start_date,
                base_spot=spot_val,
                option_type=ocfg["option_side"],
                direction=ocfg["trade_direction"],
                step=int(ocfg["strike_step"]),
                offset_strikes=int(ocfg["otm_offset_strikes"]),
                lot_size=int(ocfg["lot_size"]),
                capital_inr=float(ocfg["capital_inr"]),
                target_profit_pct=float(ocfg["target_profit_pct"]),
                max_loss_pct=float(ocfg["max_loss_pct"]),
                combo_weights=ocfg.get("combo_weights"),
            )
            st.dataframe(pd.DataFrame(obt["summary_rows"]), use_container_width=True, hide_index=True)
            if st.button("📝 Note Option EOD Today", use_container_width=True):
                rec = opt_mod.record_session_step(ostate, spot_val)
                st.success(f"Noted {rec['date']}: {rec['status']} (INR {rec['combo_net_pnl']})")
            if ostate.get("daily_logs"):
                st.dataframe(pd.DataFrame(ostate["daily_logs"][::-1]), use_container_width=True, hide_index=True)


if __name__ == "__main__":
    main()
