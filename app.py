import datetime as dt
import itertools
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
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
PASS_LOCK_30D_FILE = Path(__file__).with_name("pass_list_30d_lock.json")
PROFITABLE_COMBOS_FILE = Path(__file__).with_name("profitable_strategy_combinations.json")
PASSED_LOSS_LIST_FILE = Path(__file__).with_name("passed_strategy_losses.json")
CAPITAL_TIERS = [10000.0, 50000.0, 100000.0]

STRAT_NAMES_23 = [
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
    "Fibonacci golden pocket / OTE (0.618–0.786 + Trend/RSI/Vol)",
    "Premium–discount (SMC)",
    "ORB — opening range breakout",
    "Opening deviation (9:20 close ± 0.4011%)",
    "Sniper: BOS + consolidation + liquidity sweep + FVG",
    "Candlestick reversal (engulfing / harami)",
    "NR7 breakout",
    "POI / order-block retest",
    "BOS / CHoCH retest",
    "Equal-high / equal-low liquidity sweep",
    "#22 Shoulder + ICT (Sweep -> MSS -> FVG/OB)",
    "#23 15m ORB + 5m Close Execution & Fakeout Filter",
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
    is_open = is_weekday and (555 <= current_mins <= 930)
    return {
        "now_str": now.strftime("%Y-%m-%d %H:%M:%S IST"),
        "is_open": is_open,
        "status_label": "🟢 LIVE MARKET (NSE Open)" if is_open else "🔴 MARKET CLOSED / USING LAST BAR",
    }


# ==============================================================================
# 1. PERSISTENCE HELPERS (30-DAY LOCK + DAILY-ONCE PASS + PROFIT & LOSS LISTS)
# ==============================================================================
def load_30d_pass_lock() -> Dict[str, Any]:
    if PASS_LOCK_30D_FILE.exists():
        try:
            data = json.loads(PASS_LOCK_30D_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {}


def merge_pass_tier_records(
    existing_recs: List[Dict[str, Any]],
    new_recs: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    merged: Dict[str, Dict[str, Any]] = {}
    for r in existing_recs or []:
        cname = str(r.get("Strategy / Combination", "")).strip()
        if cname:
            merged[cname] = dict(r)
    for r in new_recs or []:
        cname = str(r.get("Strategy / Combination", "")).strip()
        if cname:
            merged[cname] = dict(r)
    return sorted(
        merged.values(),
        key=lambda x: (float(x.get("Win Rate %", 0.0)), float(x.get("Net P&L ₹", 0.0))),
        reverse=True,
    )


def save_30d_pass_lock(
    pass_by_tier_str: Dict[str, List[Dict[str, Any]]],
    lock_days: int = 30,
    force_new_cycle: bool = False,
) -> Dict[str, Any]:
    now_dt = dt.datetime.now(IST)
    existing = load_30d_pass_lock()
    locked_until_dt = None
    cycle_started_at = None

    if existing and not force_new_cycle and existing.get("locked_until"):
        try:
            parsed_until = dt.datetime.fromisoformat(existing["locked_until"])
            if parsed_until.tzinfo is None:
                parsed_until = parsed_until.replace(tzinfo=IST)
            if now_dt < parsed_until:
                locked_until_dt = parsed_until
                cycle_started_at = existing.get("cycle_started_at")
        except Exception:
            locked_until_dt = None

    if locked_until_dt is None:
        locked_until_dt = now_dt + dt.timedelta(days=lock_days)
        cycle_started_at = now_dt.strftime("%Y-%m-%d %H:%M:%S IST")
    elif not cycle_started_at:
        cycle_started_at = existing.get("last_daily_run_ist", now_dt.strftime("%Y-%m-%d %H:%M:%S"))

    existing_tiers = existing.get("tiers", {}) if (existing and not force_new_cycle) else {}
    merged_tiers: Dict[str, List[Dict[str, Any]]] = {}
    for tier_k in ["10000", "50000", "100000"]:
        merged_tiers[tier_k] = merge_pass_tier_records(
            existing_tiers.get(tier_k, []),
            pass_by_tier_str.get(tier_k, []),
        )

    days_left = max(0, (locked_until_dt.date() - now_dt.date()).days)
    payload = {
        "cycle_started_at": cycle_started_at,
        "last_daily_run_ist": now_dt.strftime("%Y-%m-%d %H:%M:%S"),
        "last_daily_run_date": now_dt.date().isoformat(),
        "locked_until": locked_until_dt.isoformat(),
        "locked_until_str": locked_until_dt.strftime("%Y-%m-%d %H:%M:%S IST"),
        "days_remaining": days_left,
        "lock_days": lock_days,
        "tiers": merged_tiers,
    }
    PASS_LOCK_30D_FILE.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload


def is_daily_pass_already_done_today(lock_data: Dict[str, Any]) -> bool:
    if not lock_data:
        return False
    today_str = dt.datetime.now(IST).date().isoformat()
    return lock_data.get("last_daily_run_date") == today_str and bool(lock_data.get("tiers"))


def load_profitable_combinations() -> List[Dict[str, Any]]:
    if PROFITABLE_COMBOS_FILE.exists():
        try:
            data = json.loads(PROFITABLE_COMBOS_FILE.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return data
        except Exception:
            pass
    return []


def sync_profitable_combinations(rows: List[Dict[str, Any]], tier_label: str) -> List[Dict[str, Any]]:
    existing = load_profitable_combinations()
    by_key: Dict[str, Dict[str, Any]] = {
        f"{item.get('tier')}::{item.get('combination')}": item for item in existing
    }
    now_str = dt.datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")
    for r in rows:
        net_pnl = float(r.get("Net P&L ₹", 0.0))
        if net_pnl > 0:
            combo_name = str(r.get("Strategy / Combination", ""))
            key = f"{tier_label}::{combo_name}"
            wins_est = max(1, int(round(float(r.get("Trades", 1)) * float(r.get("Win Rate %", 50.0)) / 100.0)))
            by_key[key] = {
                "updated_at": now_str,
                "tier": tier_label,
                "combination": combo_name,
                "profit_count": wins_est,
                "profit_pct": round(float(r.get("Return %", 0.0)), 2),
                "profit_rs": round(net_pnl, 2),
                "win_rate_pct": round(float(r.get("Win Rate %", 0.0)), 1),
            }
    updated = sorted(by_key.values(), key=lambda x: float(x.get("profit_rs", 0.0)), reverse=True)
    PROFITABLE_COMBOS_FILE.write_text(json.dumps(updated, indent=2), encoding="utf-8")
    return updated


def load_passed_strategy_losses() -> List[Dict[str, Any]]:
    if PASSED_LOSS_LIST_FILE.exists():
        try:
            data = json.loads(PASSED_LOSS_LIST_FILE.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return data
        except Exception:
            pass
    return []


def record_passed_strategy_loss_entry(
    tier_label: str,
    strategy_name: str,
    ticker: str,
    loss_rs: float,
    loss_pct: float,
    reason: str,
) -> List[Dict[str, Any]]:
    losses = load_passed_strategy_losses()
    losses.insert(
        0,
        {
            "time": dt.datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S"),
            "tier": tier_label,
            "strategy": strategy_name,
            "ticker": ticker,
            "loss_rs": round(abs(loss_rs), 2),
            "loss_pct": round(abs(loss_pct), 2),
            "reason": reason,
            "action": "REVIEW (REMOVE OR KEEP)",
        },
    )
    losses = losses[:250]
    PASSED_LOSS_LIST_FILE.write_text(json.dumps(losses, indent=2), encoding="utf-8")
    return losses


def save_passed_combinations_by_heading(
    passed_map: Dict[str, List[str]],
    win_min: float,
    win_max: float,
    start_date: str,
) -> Dict[str, Any]:
    existing = load_passed_combinations_by_heading()
    merged_headings: Dict[str, List[str]] = {}
    for k_short, k_json in [
        ("10k", "10k_passed_combinations"),
        ("50k", "50k_passed_combinations"),
        ("100k", "100k_passed_combinations"),
    ]:
        seen = set()
        combined: List[str] = []
        for item in (existing.get(k_json, []) + passed_map.get(k_short, [])):
            if item and item not in seen:
                seen.add(item)
                combined.append(item)
        merged_headings[k_json] = combined

    payload = {
        "updated_at_ist": dt.datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S"),
        "start_date": start_date,
        "win_rate_range": f"{win_min:.0f}%–{win_max:.0f}%",
        **merged_headings,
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
    cap = float(tier.get("capital", default_cap))
    tier["capital"] = cap
    tier.setdefault("positions", [])
    tier.setdefault("closed", [])

    bought_from_pos = sum(float(p.get("entry", 0.0)) * int(p.get("qty", 0)) for p in tier["positions"])
    bought_from_closed = sum(float(c.get("entry", 0.0)) * int(c.get("qty", 0)) for c in tier["closed"])
    sold_from_closed = sum(float(c.get("exit", 0.0)) * int(c.get("qty", 0)) for c in tier["closed"])
    profit_from_closed = sum(float(c.get("net_pnl", 0.0)) for c in tier["closed"] if float(c.get("net_pnl", 0.0)) > 0)
    loss_from_closed = sum(abs(float(c.get("net_pnl", 0.0))) for c in tier["closed"] if float(c.get("net_pnl", 0.0)) < 0)
    realized_net = profit_from_closed - loss_from_closed

    # Reconcile cash strictly against Initial Capital + Realized Net P&L - Currently Invested Open Positions
    expected_cash = round(cap + realized_net - bought_from_pos, 2)
    tier["cash"] = max(0.0, expected_cash)

    tier["active_invested"] = round(bought_from_pos, 2)
    tier["cumulative_bought"] = round(bought_from_pos + bought_from_closed, 2)
    tier["total_bought"] = round(bought_from_pos, 2)  # Currently active capital deployed (never exceeds 1.60L total!)
    tier["total_sold"] = round(sold_from_closed, 2)
    tier["realized_profit"] = round(profit_from_closed, 2)
    tier["realized_loss"] = round(loss_from_closed, 2)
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
    active_invested = float(tier.get("active_invested", tier.get("total_bought", 0.0)))
    cumulative_bought = float(tier.get("cumulative_bought", active_invested))
    total_sold = float(tier.get("total_sold", 0.0))

    realized_profit = float(tier.get("realized_profit", tier.get("total_profit", 0.0)))
    realized_loss = float(tier.get("realized_loss", tier.get("total_loss", 0.0)))
    realized_pnl = round(realized_profit - realized_loss, 2)

    unrealized_profit = round(
        sum(float(p.get("unrealized_pnl", 0.0)) for p in tier.get("positions", []) if float(p.get("unrealized_pnl", 0.0)) > 0),
        2,
    )
    unrealized_loss = round(
        sum(abs(float(p.get("unrealized_pnl", 0.0))) for p in tier.get("positions", []) if float(p.get("unrealized_pnl", 0.0)) < 0),
        2,
    )
    unrealized_pnl = round(unrealized_profit - unrealized_loss, 2)

    combined_profit = round(realized_profit + unrealized_profit, 2)
    combined_loss = round(realized_loss + unrealized_loss, 2)
    net_total_pnl = round(combined_profit - combined_loss, 2)

    open_market_val = round(
        sum(float(p.get("last_px", p.get("entry", 0.0))) * int(p.get("qty", 0)) for p in tier.get("positions", [])),
        2,
    )
    total_equity = round(cash + open_market_val, 2)
    return {
        "cash": round(cash, 2),
        "active_invested": round(active_invested, 2),
        "cumulative_bought": round(cumulative_bought, 2),
        "total_bought": round(active_invested, 2),
        "total_sold": round(total_sold, 2),
        "realized_profit": round(realized_profit, 2),
        "realized_loss": round(realized_loss, 2),
        "unrealized_profit": unrealized_profit,
        "unrealized_loss": unrealized_loss,
        "total_profit": combined_profit,
        "total_loss": combined_loss,
        "realized_pnl": realized_pnl,
        "unrealized_pnl": unrealized_pnl,
        "net_total_pnl": net_total_pnl,
        "total_equity": total_equity,
    }



def export_all_persistent_state() -> str:
    bundle = {
        "exported_at_ist": dt.datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S IST"),
        "auto_paper_ledger": load_paper_ledger(),
        "pass_lock_30d": load_30d_pass_lock(),
        "passed_combinations": load_passed_combinations_by_heading(),
        "eod_capital_logs": load_capital_eod_logs(),
        "profitable_combinations": load_profitable_combinations(),
        "passed_strategy_losses": load_passed_strategy_losses(),
    }
    return json.dumps(bundle, indent=2)


def import_all_persistent_state(raw_json_str: str) -> Tuple[bool, str]:
    try:
        bundle = json.loads(raw_json_str)
        if not isinstance(bundle, dict):
            return False, "Invalid backup JSON format."
        if "auto_paper_ledger" in bundle and isinstance(bundle["auto_paper_ledger"], dict):
            save_paper_ledger(bundle["auto_paper_ledger"])
        if "pass_lock_30d" in bundle and isinstance(bundle["pass_lock_30d"], dict) and bundle["pass_lock_30d"]:
            PASS_LOCK_30D_FILE.write_text(json.dumps(bundle["pass_lock_30d"], indent=2), encoding="utf-8")
        if "passed_combinations" in bundle and isinstance(bundle["passed_combinations"], dict):
            PASSED_COMBOS_FILE.write_text(json.dumps(bundle["passed_combinations"], indent=2), encoding="utf-8")
        if "eod_capital_logs" in bundle and isinstance(bundle["eod_capital_logs"], list):
            save_capital_eod_logs(bundle["eod_capital_logs"])
        if "profitable_combinations" in bundle and isinstance(bundle["profitable_combinations"], list):
            PROFITABLE_COMBOS_FILE.write_text(json.dumps(bundle["profitable_combinations"], indent=2), encoding="utf-8")
        if "passed_strategy_losses" in bundle and isinstance(bundle["passed_strategy_losses"], list):
            PASSED_LOSS_LIST_FILE.write_text(json.dumps(bundle["passed_strategy_losses"], indent=2), encoding="utf-8")
        return True, "All previous Money, Profit, Loss, 30-Day Lock & Backtest Lists restored successfully!"
    except Exception as exc:
        return False, f"Restore failed: {exc}"


# ==============================================================================
# 2. 23-STRATEGY ENGINE (#21 BASE + #22 SHOULDER/ICT + #23 15M ORB / 5M EXEC)
# ==============================================================================
def extract_15m_orb_range_ist(
    df_intraday: pd.DataFrame,
    trade_date: dt.date,
) -> Optional[Tuple[float, float]]:
    if df_intraday is None or df_intraday.empty or not isinstance(df_intraday.index, pd.DatetimeIndex):
        return None
    idx = df_intraday.index
    idx_ist = idx.tz_localize(IST) if idx.tzinfo is None else idx.tz_convert(IST)

    work = df_intraday.copy()
    work.index = idx_ist
    start_orb = dt.datetime.combine(trade_date, dt.time(9, 15), tzinfo=IST)
    end_orb = dt.datetime.combine(trade_date, dt.time(9, 30), tzinfo=IST)
    orb_df = work[(work.index >= start_orb) & (work.index < end_orb)]
    if orb_df.empty:
        return None
    hi = float(orb_df["High"].max())
    lo = float(orb_df["Low"].min())
    if not (np.isfinite(hi) and np.isfinite(lo)) or hi <= lo:
        return None
    return hi, lo


def extract_1h_sr_zone_ist(
    df_intraday: pd.DataFrame,
    trade_date: dt.date,
) -> Optional[Tuple[float, float]]:
    if df_intraday is None or df_intraday.empty or not isinstance(df_intraday.index, pd.DatetimeIndex):
        return None
    idx = df_intraday.index
    idx_ist = idx.tz_localize(IST) if idx.tzinfo is None else idx.tz_convert(IST)
    work = df_intraday.copy()
    work.index = idx_ist
    start_1h = dt.datetime.combine(trade_date, dt.time(9, 15), tzinfo=IST)
    end_1h = dt.datetime.combine(trade_date, dt.time(10, 15), tzinfo=IST)
    h1_df = work[(work.index >= start_1h) & (work.index < end_1h)]
    if h1_df.empty:
        return None
    sup = float(h1_df["Low"].min())
    res = float(h1_df["High"].max())
    if not (np.isfinite(sup) and np.isfinite(res)) or res <= sup:
        return None
    return sup, res


def is_fakeout_consolidating(
    recent_closes: np.ndarray,
    recent_highs: np.ndarray,
    recent_lows: np.ndarray,
    level: float,
    side: str,
    window: int = 3,
    tight_pct: float = 0.0025,
) -> bool:
    if len(recent_closes) < window:
        return False
    c_win = recent_closes[-window:]
    h_win = recent_highs[-window:]
    l_win = recent_lows[-window:]
    last_c = float(c_win[-1])
    tight = ((float(h_win.max()) - float(l_win.min())) / max(last_c, 1e-6)) < tight_pct
    if side == "LONG":
        return (float(h_win.max()) > level) and (last_c <= level or tight)
    return (float(l_win.min()) < level) and (last_c >= level or tight)


def generate_combinations(max_combo_size: int = 3, total_strategies: int = len(STRAT_NAMES_23)) -> List[tuple]:
    combos: List[tuple] = []
    for r in range(1, max_combo_size + 1):
        combos.extend(itertools.combinations(range(total_strategies), r))
    return combos


def add_indicators_23(df: pd.DataFrame) -> pd.DataFrame:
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
    tp_ma20 = tp.rolling(20).mean()
    mad = (tp - tp_ma20).abs().rolling(20).mean()
    d["CCI20"] = (tp - tp.rolling(20).mean()) / (0.015 * mad.replace(0, np.nan))
    d["VWAP20"] = (tp * d["Volume"]).rolling(20).sum() / d["Volume"].rolling(20).sum().replace(0, np.nan)
    return d


def compute_matrix_23(d: pd.DataFrame) -> Dict[str, np.ndarray]:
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

    entries = np.zeros((23, n), dtype=bool)
    stops = np.zeros((23, n), dtype=float)
    targets = np.zeros((23, n), dtype=float)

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

    # Upgraded Strategy #12 (index 11): True Fibonacci Golden Pocket (0.618-0.65) & OTE (0.618-0.786)
    # Confluences: Uptrend (EMA20>EMA50 & C>EMA200) + Impulse Leg (>=2x ATR) + RSI Pullback Reset + Volume & VWAP/EMA20 Reclaim
    leg_r = np.maximum(hh40 - ll40, 1e-9)
    valid_impulse = leg_r >= (2.0 * at)
    gp_618 = hh40 - 0.618 * leg_r
    ote_786 = hh40 - 0.786 * leg_r
    in_golden_ote = (l <= gp_618) & (c >= ote_786) & (c <= hh40 - 0.50 * leg_r)
    rsi_pullback_ok = (rsi >= 35.0) & (rsi <= 58.0) & (rsi >= np.roll(rsi, 1))
    vol_vwap_ok = (v >= 1.05 * va) & (c >= np.minimum(vw, e20))
    entries[11] = (
        ok
        & up
        & (c > e200)
        & valid_impulse
        & in_golden_ote
        & rsi_pullback_ok
        & vol_vwap_ok
        & bull_confirm
    )
    stops[11] = np.minimum(ote_786, low3) - 0.25 * at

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

    for i in range(15, n):
        prev_low_1 = float(np.min(l[i - 15 : i - 8]))
        prev_low_2 = float(np.min(l[i - 8 : i - 3]))
        left_sh_high = float(np.max(h[i - 12 : i - 6]))
        swept_low = (l[i - 2] < prev_low_1) and (c[i - 2] > prev_low_1)
        mss_bull = c[i - 1] > left_sh_high
        fvg_bull = (i >= 3) and (l[i - 1] > h[i - 3])
        ob_retest = (c[i] >= prev_low_2) and (fvg_bull or c[i - 2] < o[i - 2])
        if swept_low and mss_bull and ob_retest and green[i]:
            entries[21, i] = True
            stops[21, i] = min(l[i - 2], prev_low_1) - 0.15 * at[i]

    orb_hi_series = pd.Series(h).rolling(2, min_periods=1).max().to_numpy()
    orb_lo_series = pd.Series(l).rolling(2, min_periods=1).min().to_numpy()
    orb_break_bull = ok & green & (c > np.roll(orb_hi_series, 1)) & (v > 0.9 * va)
    for i in range(4, n):
        if orb_break_bull[i] and not is_fakeout_consolidating(
            c[: i + 1], h[: i + 1], l[: i + 1], float(orb_hi_series[max(0, i - 1)]), "LONG"
        ):
            entries[22, i] = True
            stops[22, i] = min(float(orb_lo_series[max(0, i - 1)]), float(low3[i])) - 0.2 * at[i]

    for k in range(23):
        risk = np.maximum(c - stops[k], c * 0.004)
        stops[k] = c - risk
        rr_mult = 2.5 if k == 11 else 2.0
        targets[k] = c + rr_mult * risk

    return {"entries": entries, "stops": stops, "targets": targets}


def calc_roundtrip_charges(buy_px: float, sell_px: float, qty: int) -> float:
    b_val = buy_px * qty
    s_val = sell_px * qty
    brk = min(20.0, max(2.0, b_val * 0.001)) + min(20.0, max(2.0, s_val * 0.001))
    stt_stamp = (b_val + s_val) * 0.001 + b_val * 0.00015
    dp_gst = 21.83 + 0.18 * brk
    return round(brk + stt_stamp + dp_gst, 2)


def simulate_trade_legs(
    o: np.ndarray,
    h: np.ndarray,
    l: np.ndarray,
    c: np.ndarray,
    entry_arr: np.ndarray,
    stop_arr: np.ndarray,
    target_arr: np.ndarray,
    max_hold: int = 15,
) -> List[Tuple[float, float]]:
    """Simulates (entry_px, exit_px) pairs once per stock & combo so 10k/50k/100k evaluate in O(1)."""
    n = len(c)
    legs: List[Tuple[float, float]] = []
    idx_candidates = np.flatnonzero(entry_arr[:-1])
    last_exit_idx = -1
    for i in idx_candidates:
        if i <= last_exit_idx:
            continue
        ep = float(o[i + 1])
        st_p = float(stop_arr[i])
        tg_p = float(target_arr[i])
        if not (np.isfinite(st_p) and np.isfinite(tg_p) and st_p < ep < tg_p):
            continue

        end_j = min(n, i + 1 + max_hold + 1)
        l_slice = l[i + 1 : end_j]
        h_slice = h[i + 1 : end_j]
        stop_hits = np.flatnonzero(l_slice <= st_p)
        tgt_hits = np.flatnonzero(h_slice >= tg_p)

        s_off = int(stop_hits[0]) if len(stop_hits) > 0 else 999999
        t_off = int(tgt_hits[0]) if len(tgt_hits) > 0 else 999999

        if s_off <= t_off and s_off < len(l_slice):
            j = i + 1 + s_off
            xp = min(float(o[j]), st_p)
        elif t_off < s_off and t_off < len(h_slice):
            j = i + 1 + t_off
            xp = max(float(o[j]), tg_p)
        else:
            j = end_j - 1
            xp = float(c[j])

        legs.append((ep, xp))
        last_exit_idx = j
    return legs


def evaluate_legs_for_capital(legs: List[Tuple[float, float]], capital_inr: float) -> List[float]:
    pnls: List[float] = []
    for ep, xp in legs:
        safe_ep = max(ep, 1e-6)
        raw_qty = capital_inr / safe_ep
        if raw_qty >= 1.0:
            qty = int(raw_qty)
            gross_inr = (xp - ep) * qty
            fee_inr = calc_roundtrip_charges(ep, xp, qty)
            pnls.append(round(gross_inr - fee_inr, 2))
        else:
            # Capital-proportional scaling when stock price exceeds tier capital (e.g., ₹10k tier)
            scale = raw_qty
            gross_inr = (xp - ep) * scale
            fee_inr = calc_roundtrip_charges(ep, xp, 1) * scale
            pnls.append(round(gross_inr - fee_inr, 2))
    return pnls


def simulate_rupee_pnl(
    d: pd.DataFrame,
    entry_arr: np.ndarray,
    stop_arr: np.ndarray,
    target_arr: np.ndarray,
    capital_inr: float,
    max_hold: int = 15,
) -> List[float]:
    legs = simulate_trade_legs(
        d["Open"].to_numpy(float),
        d["High"].to_numpy(float),
        d["Low"].to_numpy(float),
        d["Close"].to_numpy(float),
        entry_arr,
        stop_arr,
        target_arr,
        max_hold=max_hold,
    )
    return evaluate_legs_for_capital(legs, capital_inr)


@st.cache_data(ttl=3600, show_spinner=False)
def download_stock_matrices(start_date: str = "2008-01-01") -> List[tuple]:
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
            df_t = add_indicators_23(df_t)
            out.append((tk, df_t, compute_matrix_23(df_t)))
        except Exception:
            continue
    return out


@st.cache_data(ttl=300, show_spinner=False)
def fetch_5m_intraday_ist(ticker: str) -> pd.DataFrame:
    try:
        df5 = yf.download(ticker, period="2d", interval="5m", auto_adjust=True, progress=False)
        if df5 is not None and not df5.empty:
            if isinstance(df5.columns, pd.MultiIndex):
                df5.columns = df5.columns.get_level_values(0)
            return df5[["Open", "High", "Low", "Close", "Volume"]].dropna()
    except Exception:
        pass
    return pd.DataFrame()


def evaluate_live_orb_5m(ticker: str, use_1h_sr: bool = True) -> Dict[str, Any]:
    now_ist = dt.datetime.now(IST)
    trade_date = now_ist.date()
    df5 = fetch_5m_intraday_ist(ticker)
    if df5.empty:
        return {"status": "NO_5M_DATA", "ticker": ticker, "date": trade_date.isoformat()}

    idx_ist = df5.index.tz_localize(IST) if df5.index.tzinfo is None else df5.index.tz_convert(IST)
    df5_ist = df5.copy()
    df5_ist.index = idx_ist
    latest_date = df5_ist.index[-1].date()

    orb = extract_15m_orb_range_ist(df5_ist, latest_date)
    h1_zone = extract_1h_sr_zone_ist(df5_ist, latest_date) if use_1h_sr else None

    if orb is None:
        return {
            "status": "ORB_PENDING_0915_0930",
            "ticker": ticker,
            "date": latest_date.isoformat(),
            "1h_sr": h1_zone,
        }

    orb_hi, orb_lo = orb
    start_930 = dt.datetime.combine(latest_date, dt.time(9, 30), tzinfo=IST)
    post_df = df5_ist[df5_ist.index >= start_930]
    if post_df.empty:
        return {
            "status": "WAITING_POST_0930_5M_CLOSE",
            "ticker": ticker,
            "date": latest_date.isoformat(),
            "orb_high": round(orb_hi, 2),
            "orb_low": round(orb_lo, 2),
            "1h_sr": h1_zone,
        }

    c_arr = post_df["Close"].to_numpy(float)
    h_arr = post_df["High"].to_numpy(float)
    l_arr = post_df["Low"].to_numpy(float)
    last_close = float(c_arr[-1])
    last_ts = post_df.index[-1].strftime("%H:%M IST")

    if last_close > orb_hi:
        if is_fakeout_consolidating(c_arr, h_arr, l_arr, orb_hi, "LONG"):
            return {
                "status": "FAKEOUT_CONSOLIDATION_SKIPPED (BUY)",
                "ticker": ticker,
                "date": latest_date.isoformat(),
                "orb_high": round(orb_hi, 2),
                "orb_low": round(orb_lo, 2),
                "last_5m_close": round(last_close, 2),
                "time": last_ts,
                "1h_sr": h1_zone,
            }
        sl = max(orb_lo, (orb_hi + orb_lo) / 2.0)
        tgt = last_close + 2.0 * max(last_close - sl, 0.5)
        if h1_zone and last_close < h1_zone[1] < tgt:
            tgt = h1_zone[1]
        return {
            "status": "BUY_SIGNAL (5M CLOSE > 15M HIGH)",
            "ticker": ticker,
            "date": latest_date.isoformat(),
            "orb_high": round(orb_hi, 2),
            "orb_low": round(orb_lo, 2),
            "entry": round(last_close, 2),
            "sl": round(sl, 2),
            "target": round(tgt, 2),
            "time": last_ts,
            "1h_sr": h1_zone,
        }

    if last_close < orb_lo:
        if is_fakeout_consolidating(c_arr, h_arr, l_arr, orb_lo, "SHORT"):
            return {
                "status": "FAKEOUT_CONSOLIDATION_SKIPPED (SELL)",
                "ticker": ticker,
                "date": latest_date.isoformat(),
                "orb_high": round(orb_hi, 2),
                "orb_low": round(orb_lo, 2),
                "last_5m_close": round(last_close, 2),
                "time": last_ts,
                "1h_sr": h1_zone,
            }
        sl = min(orb_hi, (orb_hi + orb_lo) / 2.0)
        tgt = last_close - 2.0 * max(sl - last_close, 0.5)
        if h1_zone and tgt < h1_zone[0] < last_close:
            tgt = h1_zone[0]
        return {
            "status": "SELL_SIGNAL (5M CLOSE < 15M LOW)",
            "ticker": ticker,
            "date": latest_date.isoformat(),
            "orb_high": round(orb_hi, 2),
            "orb_low": round(orb_lo, 2),
            "entry": round(last_close, 2),
            "sl": round(sl, 2),
            "target": round(tgt, 2),
            "time": last_ts,
            "1h_sr": h1_zone,
        }

    return {
        "status": "INSIDE_15M_ORB_RANGE",
        "ticker": ticker,
        "date": latest_date.isoformat(),
        "orb_high": round(orb_hi, 2),
        "orb_low": round(orb_lo, 2),
        "last_5m_close": round(last_close, 2),
        "time": last_ts,
        "1h_sr": h1_zone,
    }


def run_all_capital_tiers_fast(
    stock_matrices: List[tuple],
    max_combo_size: int = 2,
) -> Dict[float, pd.DataFrame]:
    """Computes raw trade stats across 10k, 50k, and 100k in ONE single pass (3x faster)."""
    combos = generate_combinations(max_combo_size=max_combo_size, total_strategies=len(STRAT_NAMES_23))
    prepared_stocks = [
        (
            tk,
            df_t["Open"].to_numpy(float),
            df_t["High"].to_numpy(float),
            df_t["Low"].to_numpy(float),
            df_t["Close"].to_numpy(float),
            mat["entries"],
            mat["stops"],
            mat["targets"],
        )
        for tk, df_t, mat in stock_matrices
    ]

    rows_by_cap: Dict[float, List[Dict[str, Any]]] = {cap: [] for cap in CAPITAL_TIERS}

    for combo in combos:
        combo_legs: List[Tuple[float, float]] = []
        c_len = len(combo)
        for _, o, h, l, c, entries, stops, targets in prepared_stocks:
            if c_len == 1:
                idx0 = combo[0]
                comb_entry = entries[idx0]
                if not comb_entry.any():
                    continue
                comb_stop = stops[idx0]
                comb_target = targets[idx0]
            elif c_len == 2:
                i0, i1 = combo[0], combo[1]
                comb_entry = entries[i0] & entries[i1]
                if not comb_entry.any():
                    continue
                comb_stop = np.maximum(stops[i0], stops[i1])
                comb_target = np.minimum(targets[i0], targets[i1])
            else:
                comb_entry = np.logical_and.reduce([entries[idx] for idx in combo])
                if not comb_entry.any():
                    continue
                comb_stop = np.max([stops[idx] for idx in combo], axis=0)
                comb_target = np.min([targets[idx] for idx in combo], axis=0)

            combo_legs.extend(simulate_trade_legs(o, h, l, c, comb_entry, comb_stop, comb_target))

        combo_label = " + ".join(STRAT_NAMES_23[i] for i in combo)
        n_tr = len(combo_legs)
        for cap in CAPITAL_TIERS:
            if n_tr == 0:
                rows_by_cap[cap].append({
                    "Combo IDs": list(combo),
                    "Capital": f"₹{int(cap):,}",
                    "Size": c_len,
                    "Strategy / Combination": combo_label,
                    "Trades": 0,
                    "Win Rate %": 0.0,
                    "Profit Factor": 0.0,
                    "Net P&L ₹": 0.0,
                    "Return %": 0.0,
                })
                continue

            pnls = evaluate_legs_for_capital(combo_legs, cap)
            arr = np.array(pnls, dtype=float)
            wins = arr[arr > 0]
            losses = -arr[arr < 0]
            win_rate = float((arr > 0).mean() * 100.0)
            pf = float(wins.sum() / losses.sum()) if losses.sum() > 0 else 99.0
            net_pnl = float(arr.sum())
            ret_pct = float(net_pnl / max(cap, 1.0) * 100.0)
            rows_by_cap[cap].append({
                "Combo IDs": list(combo),
                "Capital": f"₹{int(cap):,}",
                "Size": c_len,
                "Strategy / Combination": combo_label,
                "Trades": n_tr,
                "Win Rate %": round(win_rate, 1),
                "Profit Factor": round(pf, 2),
                "Net P&L ₹": round(net_pnl, 2),
                "Return %": round(ret_pct, 2),
            })

    return {cap: pd.DataFrame(rows_by_cap[cap]) for cap in CAPITAL_TIERS}


def apply_pass_fail_filter(
    raw_tables: Dict[float, pd.DataFrame],
    min_win_rate: float,
    max_win_rate: float,
    min_trades: int,
) -> Dict[float, pd.DataFrame]:
    """Applies Win-Rate & Min-Trades filter instantaneously (<0.01s) without re-running backtest."""
    filtered: Dict[float, pd.DataFrame] = {}
    for cap, df_raw in raw_tables.items():
        if df_raw is None or df_raw.empty:
            filtered[cap] = pd.DataFrame()
            continue
        df_c = df_raw.copy()
        passed_mask = (
            (df_c["Trades"] >= int(min_trades))
            & (df_c["Net P&L ₹"] > 0)
            & (df_c["Win Rate %"] >= float(min_win_rate))
            & (df_c["Win Rate %"] <= float(max_win_rate))
        )
        df_c["EOD Status"] = np.where(passed_mask, "PASS ✅", "FAIL ❌")
        df_c = df_c.sort_values(
            ["EOD Status", "Win Rate %", "Net P&L ₹"],
            ascending=[False, False, False],
        ).reset_index(drop=True)
        filtered[cap] = df_c
    return filtered


def run_capital_tier_backtest(
    stock_matrices: List[tuple],
    max_combo_size: int = 2,
    capital_inr: float = 10000.0,
    min_win_rate: float = 40.0,
    max_win_rate: float = 100.0,
    min_trades: int = 8,
) -> pd.DataFrame:
    raw = run_all_capital_tiers_fast(stock_matrices=stock_matrices, max_combo_size=max_combo_size)
    return apply_pass_fail_filter(raw, min_win_rate, max_win_rate, min_trades)[capital_inr]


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
        abs_loss = abs(net_pnl)
        tier["total_loss"] = round(float(tier.get("total_loss", 0.0)) + abs_loss, 2)
        loss_pct = (abs_loss / max(float(pos["entry"]) * qty, 1.0)) * 100.0
        record_passed_strategy_loss_entry(
            tier_label=f"₹{int(cap_val):,}",
            strategy_name=str(pos.get("strategy", "Unknown")),
            ticker=str(pos.get("ticker", "Unknown")),
            loss_rs=abs_loss,
            loss_pct=loss_pct,
            reason=reason,
        )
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
            if (not tdf.empty and "EOD Status" in tdf.columns)
            else pd.DataFrame()
        )
        passed_names = set(passed_df["Strategy / Combination"].tolist()) if not passed_df.empty else set()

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
                    abs_loss = abs(net_pnl)
                    tier["total_loss"] = round(float(tier.get("total_loss", 0.0)) + abs_loss, 2)
                    loss_pct = (abs_loss / max(float(pos["entry"]) * qty, 1.0)) * 100.0
                    record_passed_strategy_loss_entry(
                        tier_label=f"₹{int(cap_val):,}",
                        strategy_name=str(pos.get("strategy", "Unknown")),
                        ticker=str(pos.get("ticker", "Unknown")),
                        loss_rs=abs_loss,
                        loss_pct=loss_pct,
                        reason=exit_reason,
                    )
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
                est_exit_fee = calc_roundtrip_charges(ent_px, cur_px, qty_now) if qty_now > 0 else 0.0
                pos["last_px"] = round(cur_px, 2)
                pos["unrealized_pnl"] = round((cur_px - ent_px) * qty_now - est_exit_fee, 2)
                pos["bars_held"] = int(pos.get("bars_held", 0)) + 1
                kept_positions.append(pos)

        tier["positions"] = kept_positions

        if passed_df.empty or float(tier["cash"]) <= 0:
            continue

        held_tickers = {p["ticker"] for p in tier["positions"]}
        used_strategies_now = {p.get("strategy") for p in tier["positions"]}
        losing_tickers = {
            c.get("ticker")
            for c in tier["closed"][-12:]
            if float(c.get("net_pnl", 0.0)) < 0
        }

        for _, cand_row in passed_df.iterrows():
            if float(tier["cash"]) < 10.0:
                break
            combo_ids = cand_row.get("Combo IDs", [])
            if not combo_ids:
                continue
            combo_name = cand_row["Strategy / Combination"]
            win_rt = cand_row["Win Rate %"]

            if combo_name in used_strategies_now and len(passed_df) > 1:
                continue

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
# 4. STREAMLIT UI (23 STRATEGIES + 30D LOCK + DAILY-ONCE PASS + PROFIT/LOSS LISTS)
# ==============================================================================
def main():
    st.set_page_config(
        page_title="Auto Buy/Sell (10k / 50k / 100k) + 23 Strategies + OTM/ATM/ITM",
        page_icon="🤖",
        layout="wide",
    )

    if "ledger" not in st.session_state:
        st.session_state.ledger = load_paper_ledger()

    mkt = get_market_session_info()
    st.title("🤖 Automated Buy & Sell Engine (₹10k / ₹50k / ₹100k) — 23 Strategies, 30-Day Lock & Profit/Loss Audit")
    st.caption(
        f"{mkt['status_label']} · {mkt['now_str']} · "
        "23 Strategies (#21 Base + #22 Shoulder/ICT + #23 15m ORB/5m Exec) · "
        "Daily-Once Pass List + 30-Day Lock · Live Price & Open Positions Always Fresh"
    )

    if "hide_col1_state" not in st.session_state:
        st.session_state.hide_col1_state = False
    if "hide_col2_state" not in st.session_state:
        st.session_state.hide_col2_state = False

    c1, c2, c3, c4, c5 = st.columns([1.2, 1.2, 1.4, 1.1, 1.1])
    hide_col1 = c1.checkbox("🙈 Hide Column 1", key="hide_col1_state")
    hide_col2 = c2.checkbox("🙈 Hide Column 2", key="hide_col2_state")
    win_min, win_max = c3.slider(
        "🎯 Win Rate Range (Min % → Max %)",
        min_value=0.0,
        max_value=100.0,
        value=(45.0, 100.0),
        step=1.0,
        key="win_rate_slider",
    )
    start_date = c4.text_input("Backtest Start Date", value="2008-01-01", key="bt_start_date")
    auto_trade_on = c5.toggle("🤖 Auto Buy & Sell ON", value=True, key="auto_trade_toggle")

    if auto_trade_on:
        st_autorefresh(interval=60 * 1000, key="auto_trade_tick")

    if hide_col1 and hide_col2:
        st.warning("Both columns are hidden. Uncheck at least one column above.")
        st.stop()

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
                format_func=lambda x: {1: "Singles (23)", 2: "Singles+Pairs (276)", 3: "Up to Triplets (2,047)"}[x],
            )
            min_trades = s2.number_input("Min Historical Trades", min_value=1, max_value=200, value=8, step=1)
            rotate_strat = s3.checkbox("🔄 Auto-Rotate Failing Strategy", value=True)

            b1, b2, b3 = st.columns(3)
            run_bt_btn = b1.button("🚀 Run Daily Pass Backtest", type="primary", use_container_width=True)
            run_auto_btn = b2.button("⚡ Execute Auto Buy/Sell Now", use_container_width=True)
            save_eod_btn = b3.button("🔒 Lock/Save 30d & EOD Pass", use_container_width=True)

            with st.spinner("Loading 2008–today market matrices across NSE basket..."):
                stock_matrices = download_stock_matrices(start_date=start_date)

            lock_state = load_30d_pass_lock()
            tiers_dict = lock_state.get("tiers", {}) if isinstance(lock_state.get("tiers"), dict) else {}
            has_nonempty_locked_tiers = any(len(tiers_dict.get(str(int(c)), [])) > 0 for c in CAPITAL_TIERS)
            has_active_30d_lock = False
            if lock_state.get("locked_until") and has_nonempty_locked_tiers:
                try:
                    _lu = dt.datetime.fromisoformat(lock_state["locked_until"])
                    if _lu.tzinfo is None:
                        _lu = _lu.replace(tzinfo=IST)
                    has_active_30d_lock = dt.datetime.now(IST) < _lu
                except Exception:
                    has_active_30d_lock = False

            need_raw_compute = (
                run_bt_btn
                or ("raw_cap_tables" not in st.session_state)
                or (st.session_state.get("raw_bt_key") != (start_date, max_sz))
            )
            if need_raw_compute:
                with st.spinner("⚡ Fast 1-Pass Backtest across ₹10k, ₹50k & ₹100k..."):
                    st.session_state.raw_cap_tables = run_all_capital_tiers_fast(
                        stock_matrices=stock_matrices,
                        max_combo_size=max_sz,
                    )
                    st.session_state.raw_bt_key = (start_date, max_sz)

            # Instant win-rate & min-trades filtering (<0.01s) without re-running backtest!
            cap_tables: Dict[float, pd.DataFrame] = apply_pass_fail_filter(
                raw_tables=st.session_state.raw_cap_tables,
                min_win_rate=win_min,
                max_win_rate=win_max,
                min_trades=int(min_trades),
            )

            # Merge any locked 30-day PASS strategies that aren't currently in PASS so existing 30d list is never lost
            if has_active_30d_lock and has_nonempty_locked_tiers:
                name_to_idx = {nm: idx for idx, nm in enumerate(STRAT_NAMES_23)}
                for cap in CAPITAL_TIERS:
                    recs = tiers_dict.get(str(int(cap)), [])
                    if not recs:
                        continue
                    cur_df = cap_tables.get(cap, pd.DataFrame())
                    existing_pass_names = (
                        set(cur_df[cur_df["EOD Status"].str.startswith("PASS")]["Strategy / Combination"].tolist())
                        if (not cur_df.empty and "EOD Status" in cur_df.columns)
                        else set()
                    )
                    extra_rows = []
                    for r in recs:
                        cname_saved = r.get("Strategy / Combination", "")
                        if cname_saved and cname_saved not in existing_pass_names:
                            mapped_ids = [
                                name_to_idx[part.strip()]
                                for part in cname_saved.split("+")
                                if part.strip() in name_to_idx
                            ] or [11]
                            extra_rows.append({
                                "Combo IDs": mapped_ids,
                                "Capital": f"₹{int(cap):,}",
                                "Size": len(mapped_ids),
                                "Strategy / Combination": cname_saved,
                                "Trades": int(min_trades),
                                "Win Rate %": r.get("Win Rate %", 50.0),
                                "Profit Factor": 1.5,
                                "Net P&L ₹": r.get("Net P&L ₹", 0.0),
                                "Return %": r.get("Return %", 0.0),
                                "EOD Status": "PASS ✅",
                            })
                    if extra_rows:
                        cap_tables[cap] = pd.concat([pd.DataFrame(extra_rows), cur_df], ignore_index=True)

            st.session_state.cap_tables = cap_tables

            if run_bt_btn or not has_nonempty_locked_tiers:
                tier_str_map = {
                    str(int(cap)): cap_tables[cap][
                        cap_tables[cap]["EOD Status"].str.startswith("PASS")
                    ][["Strategy / Combination", "Win Rate %", "Net P&L ₹", "Return %"]].to_dict("records")
                    for cap in CAPITAL_TIERS
                    if cap in cap_tables and not cap_tables[cap].empty and "EOD Status" in cap_tables[cap].columns
                }
                if any(len(v) > 0 for v in tier_str_map.values()):
                    lock_state = save_30d_pass_lock(tier_str_map, lock_days=30, force_new_cycle=False)

            if lock_state:
                rem_days = lock_state.get("days_remaining", "N/A")
                if lock_state.get("locked_until"):
                    try:
                        _lu_disp = dt.datetime.fromisoformat(lock_state["locked_until"])
                        if _lu_disp.tzinfo is None:
                            _lu_disp = _lu_disp.replace(tzinfo=IST)
                        rem_days = max(0, (_lu_disp.date() - dt.datetime.now(IST).date()).days)
                    except Exception:
                        pass
                st.info(
                    f"🗓️ Pass List Mode: **30-Day Lock Preserved (No Reset on Update)** · "
                    f"Started: {lock_state.get('cycle_started_at', lock_state.get('last_daily_run_ist', 'N/A'))} · "
                    f"**Active Until:** {lock_state.get('locked_until_str', 'N/A')} (**{rem_days} days left**)"
                )

            with st.expander("💾 Data Safe Guard (Backup / Restore All Profit, Loss, Cash & 30-Day Lock Data)"):
                st.caption(
                    "Code update pannalum unga old data (30-day lock remaining days, cash, profit, loss, pass/fail list) "
                    "delete aagathu. Cloud server restart aana kooda restore panna inge backup eduthu vechukalam."
                )
                bk1, bk2 = st.columns([1, 1.4])
                bk1.download_button(
                    label="⬇️ Download Full Data Backup (.json)",
                    data=export_all_persistent_state(),
                    file_name=f"trading_state_backup_{dt.datetime.now(IST).strftime('%Y%m%d_%H%M')}.json",
                    mime="application/json",
                    use_container_width=True,
                )
                uploaded_bk = bk2.file_uploader(
                    "⬆️ Restore Backup JSON (Optional)",
                    type=["json"],
                    key="restore_backup_uploader",
                    label_visibility="collapsed",
                )
                if uploaded_bk is not None:
                    ok_rest, msg_rest = import_all_persistent_state(uploaded_bk.getvalue().decode("utf-8"))
                    if ok_rest:
                        st.session_state.ledger = load_paper_ledger()
                        st.session_state.pop("cap_tables", None)
                        st.success(msg_rest)
                        st.rerun()
                    else:
                        st.error(msg_rest)


            orb_sample_ticker = st.selectbox("15m ORB + 5m Live Check Symbol", LIQUID_BASKET, index=0)
            use_1h_sr_flag = st.checkbox("Use 1-Hour (09:15–10:15 IST) S/R Target/Caution Filter", value=True)
            orb_live = evaluate_live_orb_5m(orb_sample_ticker, use_1h_sr=use_1h_sr_flag)
            st.caption(f"⏱️ #23 15m ORB + 5m Status ({orb_sample_ticker}): {orb_live}")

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

            agg_cash = 0.0
            agg_active_bought = 0.0
            agg_cum_turnover = 0.0
            agg_profit = 0.0
            agg_loss = 0.0
            for cap_v in CAPITAL_TIERS:
                ts_norm = normalize_tier_ledger(st.session_state.ledger["tiers"][str(int(cap_v))], cap_v)
                acc_v = summarize_tier_accounts(ts_norm)
                agg_cash += acc_v["cash"]
                agg_active_bought += acc_v["active_invested"]
                agg_cum_turnover += acc_v["cumulative_bought"]
                agg_profit += acc_v["total_profit"]
                agg_loss += acc_v["total_loss"]

            ov1, ov2, ov3, ov4, ov5 = st.columns(5)
            ov1.metric("💵 Total Cash Left", f"₹{agg_cash:,.2f}")
            ov2.metric("🛒 Active Invested", f"₹{agg_active_bought:,.2f}", help=f"All-time cumulative turnover: ₹{agg_cum_turnover:,.2f}")
            ov3.metric("📈 Total Profit (Realized+Live)", f"₹{agg_profit:,.2f}")
            ov4.metric("📉 Total Loss (Realized+Live)", f"₹{agg_loss:,.2f}")
            ov5.metric("💼 Total Portfolio Value", f"₹{(agg_cash + agg_active_bought + agg_profit - agg_loss):,.2f}")

            tier_tabs = st.tabs([
                "💰 ₹10,000 (10k)",
                "💰 ₹50,000 (50k)",
                "💰 ₹1,00,000 (100k)",
                "🤖 Live Auto Buy/Sell Ledger",
                "📅 EOD Pass/Fail History",
                "🏆 Profit Combos & ⚠️ Pass Losses",
            ])

            next_day_ready: Dict[str, List[str]] = {}
            for idx_t, cap_val in enumerate(CAPITAL_TIERS):
                with tier_tabs[idx_t]:
                    tdf = cap_tables.get(cap_val, pd.DataFrame())
                    if not tdf.empty and "EOD Status" in tdf.columns:
                        passed_df = tdf[tdf["EOD Status"].str.startswith("PASS")].drop(columns=["Combo IDs"], errors="ignore")
                        failed_df = tdf[tdf["EOD Status"].str.startswith("FAIL")].drop(columns=["Combo IDs"], errors="ignore")
                        sync_profitable_combinations(passed_df.to_dict("records"), f"₹{int(cap_val):,}")
                    else:
                        passed_df = pd.DataFrame()
                        failed_df = pd.DataFrame()

                    next_day_ready[f"₹{int(cap_val):,}"] = (
                        passed_df["Strategy / Combination"].tolist()
                        if not passed_df.empty and "Strategy / Combination" in passed_df.columns
                        else []
                    )

                    tier_state = normalize_tier_ledger(st.session_state.ledger["tiers"][str(int(cap_val))], cap_val)
                    acc = summarize_tier_accounts(tier_state)

                    m1, m2, m3, m4, m5 = st.columns(5)
                    m1.metric("💵 Cash Left", f"₹{acc['cash']:,.2f}")
                    m2.metric("🛒 Active Bought", f"₹{acc['active_invested']:,.2f}", help=f"Cumulative Turnover: ₹{acc['cumulative_bought']:,.2f}")
                    m3.metric("📈 Profit (Closed+Open)", f"₹{acc['total_profit']:,.2f}", help=f"Closed: ₹{acc['realized_profit']:,.2f} | Open: ₹{acc['unrealized_profit']:,.2f}")
                    m4.metric("📉 Loss (Closed+Open)", f"₹{acc['total_loss']:,.2f}", help=f"Closed: ₹{acc['realized_loss']:,.2f} | Open: ₹{acc['unrealized_loss']:,.2f}")
                    m5.metric("🧾 Net P&L (Total)", f"₹{acc['net_total_pnl']:+,.2f}")

                    st.markdown(f"**✅ PASS List ({win_min:.0f}%–{win_max:.0f}% Win Rate) — Active for Auto Buy**")
                    if passed_df.empty:
                        st.info(f"No combinations passed for ₹{int(cap_val):,} in {win_min:.0f}%–{win_max:.0f}% win rate.")
                    else:
                        st.dataframe(passed_df, width="stretch", hide_index=True)

                    with st.expander(f"❌ FAIL List ({len(failed_df)})"):
                        st.dataframe(failed_df.head(200), width="stretch", hide_index=True)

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
                        st.dataframe(pd.DataFrame(ts["positions"]), width="stretch", hide_index=True)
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
                        st.dataframe(pd.DataFrame(ts["closed"][::-1]), width="stretch", hide_index=True)

                if ledger.get("events"):
                    st.subheader("Recent Automated Execution Log")
                    st.dataframe(pd.DataFrame(ledger["events"][:60]), width="stretch", hide_index=True)

            if save_eod_btn:
                today_str = dt.datetime.now(IST).date().isoformat()
                logs = load_capital_eod_logs()
                record = {
                    "date": today_str,
                    "saved_at_ist": dt.datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S"),
                    "win_rate_band": f"{win_min:.0f}%–{win_max:.0f}%",
                    "pass_10k": next_day_ready.get("₹10,000", [])[:15],
                    "pass_50k": next_day_ready.get("₹50,000", [])[:15],
                    "pass_100k": next_day_ready.get("₹1,00,000", [])[:15],
                }
                logs = [x for x in logs if x["date"] != today_str] + [record]
                save_capital_eod_logs(logs)
                tier_str_map = {
                    str(int(cap)): cap_tables[cap][
                        cap_tables[cap]["EOD Status"].str.startswith("PASS")
                    ][["Strategy / Combination", "Win Rate %", "Net P&L ₹", "Return %"]].to_dict("records")
                    for cap in CAPITAL_TIERS
                    if cap in cap_tables and not cap_tables[cap].empty and "EOD Status" in cap_tables[cap].columns
                }
                if tier_str_map:
                    save_30d_pass_lock(tier_str_map, lock_days=30, force_new_cycle=False)
                st.success(f"Saved EOD Pass/Fail Snapshot & 30-Day Lock for {today_str}!")

            with tier_tabs[4]:
                saved_logs = load_capital_eod_logs()
                if not saved_logs:
                    st.caption("No EOD snapshots saved yet.")
                else:
                    st.dataframe(pd.DataFrame(saved_logs[::-1]), width="stretch", hide_index=True)

            with tier_tabs[5]:
                st.subheader("🏆 Profitable Strategy Combinations List")
                prof_list = load_profitable_combinations()
                if prof_list:
                    st.dataframe(pd.DataFrame(prof_list), width="stretch", hide_index=True)
                else:
                    st.caption("Profitable combinations will appear here once evaluated/recorded.")

                st.divider()
                st.subheader("⚠️ Losses on PASSED Strategies (Review to Remove or Keep)")
                loss_list = load_passed_strategy_losses()
                if loss_list:
                    st.dataframe(pd.DataFrame(loss_list), width="stretch", hide_index=True)
                else:
                    st.caption("No losses recorded on PASSED strategies yet.")

            passed_by_tier = {
                "10k": next_day_ready.get("₹10,000", []),
                "50k": next_day_ready.get("₹50,000", []),
                "100k": next_day_ready.get("₹1,00,000", []),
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
            st.dataframe(pd.DataFrame(obt["summary_rows"]), width="stretch", hide_index=True)
            if st.button("📝 Note Option EOD Today", use_container_width=True):
                rec = opt_mod.record_session_step(ostate, spot_val)
                st.success(f"Noted {rec['date']}: {rec['status']} (INR {rec['combo_net_pnl']})")
            if ostate.get("daily_logs"):
                st.dataframe(pd.DataFrame(ostate["daily_logs"][::-1]), width="stretch", hide_index=True)


if __name__ == "__main__":
    main()
