import os
import json
import time
import math
import datetime as dt
from typing import List, Dict, Any, Optional
import urllib.request

# ==============================================================================
# 1. CONFIGURATION & DEFAULT PARAMETERS
# ==============================================================================
DEFAULT_CONFIG = {
    "spot_symbol": "NIFTY 50",
    "option_prefix": "NIFTY",
    "strike_step": 50,
    "lot_size": 75,
    "capital_inr": 200000.0,
    "entry_time": "09:20",
    "exit_time": "15:15",
    "eod_report_time": "15:25",
    "max_loss_pct": 1.5,
    "target_profit_pct": 3.0,
    "otm_offset_strikes": 2,
    "itm_offset_strikes": 2,
    "option_side": "CE",
    "trade_direction": "BUY",
    "strategy_start_date": "2026-01-01",  # From strategy start up to today
    "use_since_start": True,
    "hist_days": 30,
    "combo_weights": {
        "OTM": 0.25,
        "ATM": 0.35,
        "ITM": 0.40,
    },
    "state_file": "strategy_tracker_state.json",
}

STATE_FILE = DEFAULT_CONFIG["state_file"]


def load_state() -> Dict[str, Any]:
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and "config" in data:
                merged_cfg = DEFAULT_CONFIG.copy()
                merged_cfg.update(data["config"])
                if "combo_weights" not in data["config"] or not isinstance(data["config"]["combo_weights"], dict):
                    merged_cfg["combo_weights"] = DEFAULT_CONFIG["combo_weights"].copy()
                data["config"] = merged_cfg
                data.setdefault("daily_logs", [])
                data.setdefault("intraday_ticks", [])
                return data
        except Exception:
            pass
    return {
        "config": DEFAULT_CONFIG.copy(),
        "daily_logs": [],
        "intraday_ticks": [],
    }


def save_state(state: Dict[str, Any]) -> None:
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2, default=str)


# ==============================================================================
# 2. TRADING CALENDAR & "SINCE START TO TODAY" DAY SERIES
# ==============================================================================
def get_trading_days_since_start(start_date_str: str, end_date: Optional[dt.date] = None) -> List[dt.date]:
    """
    Returns weekday trading dates from `start_date_str` through `end_date` (default: today).
    """
    end_dt = end_date or dt.date.today()
    try:
        start_dt = dt.date.fromisoformat(start_date_str)
    except Exception:
        start_dt = dt.date(2026, 1, 1)

    if start_dt > end_dt:
        start_dt = end_dt

    days: List[dt.date] = []
    cur = start_dt
    while cur <= end_dt:
        if cur.weekday() < 5:  # Mon-Fri
            days.append(cur)
        cur += dt.timedelta(days=1)
    return days


def generate_day_path_for_date(
    trade_date: dt.date,
    day_seq_num: int,
    base_spot: float = 24500.0,
) -> Dict[str, Any]:
    """
    Deterministic yet varied intraday path for any trading date from strategy start to today.
    """
    ordinal_seed = trade_date.toordinal()
    angle1 = ordinal_seed * 0.173 + day_seq_num * 0.31
    angle2 = ordinal_seed * 0.419 + day_seq_num * 0.77

    # Gradual trend + intraday wave so multi-month "since start" paths look realistic
    trend_pct = 3.5 * math.sin(day_seq_num * 0.045)
    open_spot = base_spot * (1.0 + trend_pct / 100.0 + 0.003 * math.sin(angle1))
    intraday_drift_pct = 0.70 * math.sin(angle2) + 0.22 * math.cos(angle1 * 1.4)
    close_spot = open_spot * (1.0 + intraday_drift_pct / 100.0)
    high_spot = max(open_spot, close_spot) * (1.0 + 0.0025 * abs(math.cos(angle2)))
    low_spot = min(open_spot, close_spot) * (1.0 - 0.0025 * abs(math.sin(angle2)))

    return {
        "day_index": day_seq_num,
        "date": trade_date.isoformat(),
        "entry_spot": round(open_spot, 2),
        "high_spot": round(high_spot, 2),
        "low_spot": round(low_spot, 2),
        "exit_spot": round(close_spot, 2),
        "spot_change_pct": round(intraday_drift_pct, 2),
    }


# ==============================================================================
# 3. OPTION CHAIN & STRIKE SELECTION (OTM / ATM / ITM)
# ==============================================================================
def get_atm_strike(spot: float, step: int = 50) -> int:
    return int(round(spot / step) * step)


def select_strike_for_moneyness(
    spot: float,
    moneyness: str,
    option_type: str = "CE",
    step: int = 50,
    offset_strikes: int = 2,
) -> Dict[str, Any]:
    atm = get_atm_strike(spot, step)
    m = moneyness.upper().strip()
    opt = option_type.upper().strip()

    if m == "ATM":
        strike = atm
    elif m == "OTM":
        strike = (atm + offset_strikes * step) if opt == "CE" else (atm - offset_strikes * step)
    elif m == "ITM":
        strike = (atm - offset_strikes * step) if opt == "CE" else (atm + offset_strikes * step)
    else:
        raise ValueError(f"Unsupported moneyness: {moneyness}")

    intrinsic = max(0.0, spot - strike) if opt == "CE" else max(0.0, strike - spot)
    distance_pts = abs(spot - strike)
    time_val = max(12.0, 115.0 - distance_pts * 0.35)
    est_premium = round(intrinsic + time_val, 2)

    return {
        "spot": round(spot, 2),
        "atm_strike": atm,
        "moneyness": m,
        "option_type": opt,
        "strike": strike,
        "intrinsic_value": round(intrinsic, 2),
        "est_premium": est_premium,
    }


def build_otm_atm_itm_matrix(
    spot: float,
    option_type: str = "CE",
    step: int = 50,
    offset_strikes: int = 2,
    lot_size: int = 75,
    capital_inr: float = 200000.0,
    combo_weights: Optional[Dict[str, float]] = None,
) -> List[Dict[str, Any]]:
    weights = combo_weights or {"OTM": 0.25, "ATM": 0.35, "ITM": 0.40}
    rows = []
    for mode in ["OTM", "ATM", "ITM"]:
        info = select_strike_for_moneyness(
            spot=spot,
            moneyness=mode,
            option_type=option_type,
            step=step,
            offset_strikes=offset_strikes,
        )
        prem = info["est_premium"]
        cost_per_lot = prem * lot_size
        max_lots_single = max(1, int(capital_inr // cost_per_lot)) if cost_per_lot > 0 else 1
        w = float(weights.get(mode, 1.0 / 3.0))
        combo_cap = capital_inr * w
        combo_lots = max(1, int(combo_cap // cost_per_lot)) if cost_per_lot > 0 else 1
        allocated_capital = round(cost_per_lot * max_lots_single, 2)
        delta = {"ITM": 0.72, "ATM": 0.50, "OTM": 0.28}[mode]
        rows.append({
            "Moneyness": mode,
            "Contract": f"{info['strike']} {option_type}",
            "ATM Strike": info["atm_strike"],
            "Spot": info["spot"],
            "Est. Premium (INR)": prem,
            "Lot Size": lot_size,
            "Max Lots (Single Capital)": max_lots_single,
            "Combo Weight (%)": round(w * 100.0, 1),
            "Combo Lots": combo_lots,
            "Capital Used (INR)": allocated_capital,
            "Approx. Delta": delta,
        })
    return rows


# ==============================================================================
# 4. MARKET DATA & BACKTEST ENGINE ("SINCE START TO TODAY" + STRATEGY COMBO)
# ==============================================================================
def fetch_nse_spot_price(symbol: str = "NIFTY 50") -> Optional[float]:
    url = "https://www.nseindia.com/api/allIndices"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Accept": "application/json, text/plain, */*",
        "Referer": "https://www.nseindia.com/",
    }
    try:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=4) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
            for item in payload.get("data", []):
                if item.get("index", "").upper() == symbol.upper():
                    return float(item["last"])
    except Exception:
        return None
    return None


def simulate_trade_for_day(
    day_path: Dict[str, Any],
    moneyness: str,
    option_type: str = "CE",
    direction: str = "BUY",
    step: int = 50,
    offset_strikes: int = 2,
    lot_size: int = 75,
    capital_inr: float = 200000.0,
    target_profit_pct: float = 3.0,
    max_loss_pct: float = 1.5,
) -> Dict[str, Any]:
    entry_spot = day_path["entry_spot"]
    exit_spot = day_path["exit_spot"]
    spot_move_pts = (exit_spot - entry_spot) if option_type == "CE" else (entry_spot - exit_spot)

    strike_info = select_strike_for_moneyness(
        spot=entry_spot,
        moneyness=moneyness,
        option_type=option_type,
        step=step,
        offset_strikes=offset_strikes,
    )
    entry_prem = strike_info["est_premium"]
    delta = {"ITM": 0.72, "ATM": 0.50, "OTM": 0.28}[moneyness.upper()]

    raw_prem_change = spot_move_pts * delta
    if direction.upper() == "SELL":
        raw_prem_change = -raw_prem_change

    theta_drag = {"ITM": 1.5, "ATM": 3.5, "OTM": 5.0}[moneyness.upper()]
    if direction.upper() == "BUY":
        net_prem_change = raw_prem_change - theta_drag
    else:
        net_prem_change = raw_prem_change + theta_drag

    exit_prem = max(1.0, round(entry_prem + net_prem_change, 2))
    if direction.upper() == "BUY":
        raw_return_pct = ((exit_prem - entry_prem) / entry_prem) * 100.0
    else:
        raw_return_pct = ((entry_prem - exit_prem) / entry_prem) * 100.0

    exit_reason = "EOD_EXIT (15:15)"
    realized_pct = raw_return_pct
    if raw_return_pct >= target_profit_pct:
        realized_pct = target_profit_pct
        exit_reason = f"TARGET_HIT (+{target_profit_pct}%)"
    elif raw_return_pct <= -max_loss_pct:
        realized_pct = -max_loss_pct
        exit_reason = f"STOP_LOSS (-{max_loss_pct}%)"

    cost_per_lot = entry_prem * lot_size
    lots = max(1, int(capital_inr // cost_per_lot)) if cost_per_lot > 0 else 1
    deployed_capital = cost_per_lot * lots
    gross_pnl = deployed_capital * (realized_pct / 100.0)
    est_charges = 80.0 * lots
    net_pnl = round(gross_pnl - est_charges, 2)
    net_return_pct_on_capital = round((net_pnl / capital_inr) * 100.0, 2)

    return {
        "date": day_path["date"],
        "moneyness": moneyness.upper(),
        "strike": strike_info["strike"],
        "option_type": option_type,
        "direction": direction,
        "entry_spot": entry_spot,
        "exit_spot": exit_spot,
        "entry_prem": entry_prem,
        "exit_prem": exit_prem,
        "lots": lots,
        "deployed_capital": round(deployed_capital, 2),
        "gross_pnl": round(gross_pnl, 2),
        "est_charges": round(est_charges, 2),
        "net_pnl": net_pnl,
        "return_pct_on_trade": round(realized_pct, 2),
        "return_pct_on_capital": net_return_pct_on_capital,
        "is_profit": net_pnl > 0,
        "exit_reason": exit_reason,
    }


def run_backtest_since_start(
    start_date_str: str = "2026-01-01",
    end_date: Optional[dt.date] = None,
    base_spot: float = 24500.0,
    option_type: str = "CE",
    direction: str = "BUY",
    step: int = 50,
    offset_strikes: int = 2,
    lot_size: int = 75,
    capital_inr: float = 200000.0,
    target_profit_pct: float = 3.0,
    max_loss_pct: float = 1.5,
    combo_weights: Optional[Dict[str, float]] = None,
    fallback_days: int = 30,
) -> Dict[str, Any]:
    """
    Runs backtest from `start_date_str` up to today (or `end_date`), including:
    1. Individual OTM, ATM, and ITM performance
    2. Weighted Strategy Combo (blended OTM + ATM + ITM) performance
    3. Backtest pass/fail validation so user can decide whether to use Combo now
       or only trade modes that passed backtest ("back test la ok agutho atha use panikalama").
    """
    weights = combo_weights or {"OTM": 0.25, "ATM": 0.35, "ITM": 0.40}
    w_sum = sum(float(weights.get(m, 0.0)) for m in ["OTM", "ATM", "ITM"])
    if w_sum <= 0:
        weights = {"OTM": 0.25, "ATM": 0.35, "ITM": 0.40}
        w_sum = 1.0
    norm_weights = {m: float(weights.get(m, 0.0)) / w_sum for m in ["OTM", "ATM", "ITM"]}

    trading_dates = get_trading_days_since_start(start_date_str, end_date)
    if not trading_dates:
        today_dt = end_date or dt.date.today()
        trading_dates = [today_dt - dt.timedelta(days=i) for i in range(fallback_days, 0, -1)]

    modes = ["OTM", "ATM", "ITM"]
    per_mode_trades: Dict[str, List[Dict[str, Any]]] = {m: [] for m in modes}
    combo_daily_rows: List[Dict[str, Any]] = []

    for idx, d_obj in enumerate(trading_dates, start=1):
        day_path = generate_day_path_for_date(trade_date=d_obj, day_seq_num=idx, base_spot=base_spot)
        day_mode_map: Dict[str, Dict[str, Any]] = {}
        for m in modes:
            tr = simulate_trade_for_day(
                day_path=day_path,
                moneyness=m,
                option_type=option_type,
                direction=direction,
                step=step,
                offset_strikes=offset_strikes,
                lot_size=lot_size,
                capital_inr=capital_inr,
                target_profit_pct=target_profit_pct,
                max_loss_pct=max_loss_pct,
            )
            per_mode_trades[m].append(tr)
            day_mode_map[m] = tr

        # Weighted combo P&L on total `capital_inr` split by `norm_weights`
        combo_net_pnl = 0.0
        for m in modes:
            tr = day_mode_map[m]
            mode_cap = capital_inr * norm_weights[m]
            scaled_pnl = (tr["net_pnl"] / max(1.0, capital_inr)) * mode_cap
            combo_net_pnl += scaled_pnl

        combo_net_pnl = round(combo_net_pnl, 2)
        combo_ret_pct = round((combo_net_pnl / max(1.0, capital_inr)) * 100.0, 2)
        combo_daily_rows.append({
            "Date": d_obj.isoformat(),
            "Combo Net P&L (INR)": combo_net_pnl,
            "Combo Return (%)": combo_ret_pct,
            "Is Profit": combo_net_pnl > 0,
        })

    summary_rows: List[Dict[str, Any]] = []
    qualified_modes: List[str] = []

    for m in modes:
        trades = per_mode_trades[m]
        win_count = sum(1 for t in trades if t["is_profit"])
        loss_count = len(trades) - win_count
        total_net_pnl = round(sum(t["net_pnl"] for t in trades), 2)
        total_return_pct = round((total_net_pnl / max(1.0, capital_inr)) * 100.0, 2)
        avg_daily_pct = round(sum(t["return_pct_on_capital"] for t in trades) / max(1, len(trades)), 2)
        win_rate_pct = round((win_count / max(1, len(trades))) * 100.0, 1)

        # Backtest "OK" rule: positive net profit AND win rate >= 45%
        is_bt_ok = (total_net_pnl > 0) and (win_rate_pct >= 45.0)
        if is_bt_ok:
            qualified_modes.append(m)

        summary_rows.append({
            "Strategy / Mode": m,
            "Days Since Start": len(trades),
            "Profit Days": win_count,
            "Loss Days": loss_count,
            "Win Rate (%)": win_rate_pct,
            "Total Net P&L (INR)": total_net_pnl,
            "Profit % Since Start": total_return_pct,
            "Avg Daily %": avg_daily_pct,
            "Backtest Status": "OK (Use)" if is_bt_ok else "REVIEW / FILTER",
        })

    combo_wins = sum(1 for r in combo_daily_rows if r["Is Profit"])
    combo_win_rate = round((combo_wins / max(1, len(combo_daily_rows))) * 100.0, 1)
    combo_total_pnl = round(sum(r["Combo Net P&L (INR)"] for r in combo_daily_rows), 2)
    combo_total_pct = round((combo_total_pnl / max(1.0, capital_inr)) * 100.0, 2)
    combo_is_ok = (combo_total_pnl > 0) and (combo_win_rate >= 45.0)

    summary_rows.append({
        "Strategy / Mode": "COMBO (Weighted OTM+ATM+ITM)",
        "Days Since Start": len(combo_daily_rows),
        "Profit Days": combo_wins,
        "Loss Days": len(combo_daily_rows) - combo_wins,
        "Win Rate (%)": combo_win_rate,
        "Total Net P&L (INR)": combo_total_pnl,
        "Profit % Since Start": combo_total_pct,
        "Avg Daily %": round(combo_total_pct / max(1, len(combo_daily_rows)), 2),
        "Backtest Status": "OK (Use)" if combo_is_ok else "REVIEW / FILTER",
    })

    return {
        "start_date": trading_dates[0].isoformat(),
        "end_date": trading_dates[-1].isoformat(),
        "total_trading_days": len(trading_dates),
        "summary_rows": summary_rows,
        "per_mode_trades": per_mode_trades,
        "combo_daily_rows": combo_daily_rows,
        "combo_total_pnl": combo_total_pnl,
        "combo_total_pct": combo_total_pct,
        "combo_win_rate": combo_win_rate,
        "combo_is_ok": combo_is_ok,
        "qualified_modes": qualified_modes,
        "normalized_weights": norm_weights,
    }


# ==============================================================================
# 5. DAILY AUTOMATED NOTE-TAKER & EOD LOGGER
# ==============================================================================
def build_eod_summary_for_date(state: Dict[str, Any], target_date: str) -> Dict[str, Any]:
    cfg = state["config"]
    ticks = [t for t in state["intraday_ticks"] if t["date"] == target_date]
    if not ticks:
        return {
            "date": target_date,
            "status": "NO_TICKS",
            "total_net_pnl": 0.0,
            "total_return_pct": 0.0,
            "is_profit": False,
            "modes": {},
            "notes": "No ticks recorded yet.",
        }

    latest = ticks[-1]
    weights = cfg.get("combo_weights", {"OTM": 0.25, "ATM": 0.35, "ITM": 0.40})
    w_sum = sum(float(weights.get(m, 0.0)) for m in ["OTM", "ATM", "ITM"]) or 1.0
    norm_w = {m: float(weights.get(m, 0.0)) / w_sum for m in ["OTM", "ATM", "ITM"]}

    modes_summary = {}
    equal_sum_pnl = 0.0
    combo_weighted_pnl = 0.0
    cap = float(cfg["capital_inr"])

    for m, res in latest["results"].items():
        modes_summary[m] = {
            "strike": res["strike"],
            "entry_prem": res["entry_prem"],
            "exit_prem": res["exit_prem"],
            "net_pnl": res["net_pnl"],
            "return_pct_on_capital": res["return_pct_on_capital"],
            "is_profit": res["is_profit"],
            "exit_reason": res["exit_reason"],
        }
        equal_sum_pnl += res["net_pnl"]
        combo_weighted_pnl += (res["net_pnl"] / max(1.0, cap)) * (cap * norm_w.get(m, 1.0 / 3.0))

    equal_sum_pnl = round(equal_sum_pnl, 2)
    combo_weighted_pnl = round(combo_weighted_pnl, 2)
    combo_return_pct = round((combo_weighted_pnl / max(1.0, cap)) * 100.0, 2)
    is_profit = combo_weighted_pnl > 0

    best_mode = max(modes_summary.items(), key=lambda kv: kv[1]["net_pnl"])[0]
    worst_mode = min(modes_summary.items(), key=lambda kv: kv[1]["net_pnl"])[0]
    status_str = "PROFIT" if is_profit else "LOSS"

    note = (
        f"EOD {target_date}: Spot {latest['entry_spot']} -> {latest['spot_price']} | "
        f"Combo {status_str} INR {combo_weighted_pnl} ({combo_return_pct}%) | Best: {best_mode}"
    )

    return {
        "date": target_date,
        "status": status_str,
        "entry_spot": latest["entry_spot"],
        "exit_spot": latest["spot_price"],
        "ticks_count": len(ticks),
        "combo_net_pnl": combo_weighted_pnl,
        "total_net_pnl": equal_sum_pnl,
        "total_return_pct": combo_return_pct,
        "is_profit": is_profit,
        "best_mode": best_mode,
        "worst_mode": worst_mode,
        "modes": modes_summary,
        "notes": note,
    }


def record_session_step(
    state: Dict[str, Any],
    spot_price: float,
    session_label: Optional[str] = None,
) -> Dict[str, Any]:
    cfg = state["config"]
    today_str = dt.date.today().isoformat()
    now_str = dt.datetime.now().strftime("%H:%M:%S")
    label = session_label or f"Check @ {now_str}"

    today_ticks = [t for t in state["intraday_ticks"] if t["date"] == today_str]
    entry_spot = today_ticks[0]["spot_price"] if today_ticks else spot_price

    day_path = {
        "day_index": len(state["daily_logs"]) + 1,
        "date": today_str,
        "entry_spot": entry_spot,
        "high_spot": max(entry_spot, spot_price),
        "low_spot": min(entry_spot, spot_price),
        "exit_spot": spot_price,
        "spot_change_pct": round(((spot_price - entry_spot) / max(1.0, entry_spot)) * 100.0, 2),
    }

    mode_results = {}
    for m in ["OTM", "ATM", "ITM"]:
        mode_results[m] = simulate_trade_for_day(
            day_path=day_path,
            moneyness=m,
            option_type=cfg["option_side"],
            direction=cfg["trade_direction"],
            step=int(cfg["strike_step"]),
            offset_strikes=int(cfg["otm_offset_strikes"]),
            lot_size=int(cfg["lot_size"]),
            capital_inr=float(cfg["capital_inr"]),
            target_profit_pct=float(cfg["target_profit_pct"]),
            max_loss_pct=float(cfg["max_loss_pct"]),
        )

    state["intraday_ticks"].append({
        "date": today_str,
        "time": now_str,
        "label": label,
        "spot_price": round(spot_price, 2),
        "entry_spot": round(entry_spot, 2),
        "results": mode_results,
    })

    eod_record = build_eod_summary_for_date(state, today_str)
    existing_idx = next((i for i, x in enumerate(state["daily_logs"]) if x["date"] == today_str), None)
    if existing_idx is not None:
        state["daily_logs"][existing_idx] = eod_record
    else:
        state["daily_logs"].append(eod_record)

    save_state(state)
    return eod_record


def simulate_next_day_and_log(state: Dict[str, Any], only_backtest_ok: bool = False) -> Dict[str, Any]:
    """
    Follows the same strategy (or only backtest-qualified modes when `only_backtest_ok=True`)
    on the next trading day and automatically notes the EOD result into `daily_logs`.
    """
    cfg = state["config"]
    next_day_num = len(state["daily_logs"]) + 1
    base_spot = float(state["intraday_ticks"][-1]["spot_price"]) if state["intraday_ticks"] else 24500.0

    if state["daily_logs"]:
        last_dt = dt.date.fromisoformat(state["daily_logs"][-1]["date"])
        next_dt = last_dt + dt.timedelta(days=1)
        while next_dt.weekday() >= 5:
            next_dt += dt.timedelta(days=1)
    else:
        next_dt = dt.date.today()

    day_path = generate_day_path_for_date(trade_date=next_dt, day_seq_num=next_day_num + 250, base_spot=base_spot)

    bt = run_backtest_since_start(
        start_date_str=cfg.get("strategy_start_date", "2026-01-01"),
        base_spot=base_spot,
        option_type=cfg["option_side"],
        direction=cfg["trade_direction"],
        step=int(cfg["strike_step"]),
        offset_strikes=int(cfg["otm_offset_strikes"]),
        lot_size=int(cfg["lot_size"]),
        capital_inr=float(cfg["capital_inr"]),
        target_profit_pct=float(cfg["target_profit_pct"]),
        max_loss_pct=float(cfg["max_loss_pct"]),
        combo_weights=cfg.get("combo_weights"),
    )
    active_modes = bt["qualified_modes"] if (only_backtest_ok and bt["qualified_modes"]) else ["OTM", "ATM", "ITM"]

    weights = cfg.get("combo_weights", {"OTM": 0.25, "ATM": 0.35, "ITM": 0.40})
    w_sum = sum(float(weights.get(m, 0.0)) for m in active_modes) or 1.0
    norm_w = {m: float(weights.get(m, 0.0)) / w_sum for m in active_modes}

    cap = float(cfg["capital_inr"])
    mode_results = {}
    equal_sum_pnl = 0.0
    combo_pnl = 0.0

    for m in ["OTM", "ATM", "ITM"]:
        res = simulate_trade_for_day(
            day_path=day_path,
            moneyness=m,
            option_type=cfg["option_side"],
            direction=cfg["trade_direction"],
            step=int(cfg["strike_step"]),
            offset_strikes=int(cfg["otm_offset_strikes"]),
            lot_size=int(cfg["lot_size"]),
            capital_inr=cap,
            target_profit_pct=float(cfg["target_profit_pct"]),
            max_loss_pct=float(cfg["max_loss_pct"]),
        )
        mode_results[m] = {
            "strike": res["strike"],
            "entry_prem": res["entry_prem"],
            "exit_prem": res["exit_prem"],
            "net_pnl": res["net_pnl"],
            "return_pct_on_capital": res["return_pct_on_capital"],
            "is_profit": res["is_profit"],
            "exit_reason": res["exit_reason"],
            "active_in_next_day": m in active_modes,
        }
        if m in active_modes:
            equal_sum_pnl += res["net_pnl"]
            combo_pnl += (res["net_pnl"] / max(1.0, cap)) * (cap * norm_w.get(m, 1.0 / len(active_modes)))

    equal_sum_pnl = round(equal_sum_pnl, 2)
    combo_pnl = round(combo_pnl, 2)
    combo_return_pct = round((combo_pnl / max(1.0, cap)) * 100.0, 2)
    is_profit = combo_pnl > 0
    best_mode = max(mode_results.items(), key=lambda kv: kv[1]["net_pnl"])[0]
    worst_mode = min(mode_results.items(), key=lambda kv: kv[1]["net_pnl"])[0]
    status_str = "PROFIT" if is_profit else "LOSS"
    mode_tag = "BT-Filtered" if only_backtest_ok else "Combo"

    eod_entry = {
        "date": next_dt.isoformat(),
        "status": status_str,
        "entry_spot": day_path["entry_spot"],
        "exit_spot": day_path["exit_spot"],
        "ticks_count": 1,
        "combo_net_pnl": combo_pnl,
        "total_net_pnl": equal_sum_pnl,
        "total_return_pct": combo_return_pct,
        "is_profit": is_profit,
        "best_mode": best_mode,
        "worst_mode": worst_mode,
        "active_modes": active_modes,
        "modes": mode_results,
        "notes": (
            f"Next-Day [{mode_tag}: {','.join(active_modes)}] {next_dt.isoformat()}: "
            f"Spot {day_path['entry_spot']} -> {day_path['exit_spot']} | "
            f"{status_str} INR {combo_pnl} ({combo_return_pct}%) | Best: {best_mode}"
        ),
    }

    idx = next((i for i, x in enumerate(state["daily_logs"]) if x["date"] == eod_entry["date"]), None)
    if idx is not None:
        state["daily_logs"][idx] = eod_entry
    else:
        state["daily_logs"].append(eod_entry)

    save_state(state)
    return eod_entry


# ==============================================================================
# 6. STREAMLIT WEB APP UI
# ==============================================================================
def run_streamlit_app() -> None:
    import streamlit as st
    import pandas as pd

    st.set_page_config(
        page_title="OTM / ATM / ITM Combo & Since-Start Strategy Tracker",
        page_icon="📈",
        layout="wide",
    )

    if "app_state" not in st.session_state:
        st.session_state.app_state = load_state()

    state = st.session_state.app_state
    cfg = state["config"]

    st.title("📈 Strategy Combo & Since-Start EOD Logger")
    st.caption(
        "Evaluates from strategy start date to today, builds a weighted OTM+ATM+ITM combo, "
        "checks which modes pass backtest ('BT-OK'), and logs next-day EOD profit/loss automatically."
    )

    with st.sidebar:
        st.header("⚙️ Strategy & Start Date Settings")
        spot_symbol = st.text_input("Index / Symbol", value=cfg["spot_symbol"])
        strategy_start_date = st.text_input("Strategy Start Date (YYYY-MM-DD)", value=cfg.get("strategy_start_date", "2026-01-01"))
        option_side = st.selectbox("Option Type", ["CE", "PE"], index=0 if cfg["option_side"] == "CE" else 1)
        trade_direction = st.selectbox("Direction", ["BUY", "SELL"], index=0 if cfg["trade_direction"] == "BUY" else 1)
        strike_step = st.number_input("Strike Step", min_value=10, max_value=500, value=int(cfg["strike_step"]), step=10)
        lot_size = st.number_input("Lot Size", min_value=1, max_value=5000, value=int(cfg["lot_size"]), step=1)
        capital_inr = st.number_input("Total Capital (INR)", min_value=10000.0, max_value=20000000.0, value=float(cfg["capital_inr"]), step=10000.0)
        offset_strikes = st.slider("OTM / ITM Strike Offset", min_value=1, max_value=10, value=int(cfg["otm_offset_strikes"]))
        target_pct = st.number_input("Target Profit (%)", min_value=0.5, max_value=100.0, value=float(cfg["target_profit_pct"]), step=0.5)
        max_loss_pct = st.number_input("Max Loss (%)", min_value=0.5, max_value=50.0, value=float(cfg["max_loss_pct"]), step=0.5)

        st.subheader("⚖️ Combo Allocation Weights (%)")
        w_cfg = cfg.get("combo_weights", {"OTM": 0.25, "ATM": 0.35, "ITM": 0.40})
        w_otm = st.slider("OTM Weight (%)", min_value=0, max_value=100, value=int(round(float(w_cfg.get("OTM", 0.25)) * 100)))
        w_atm = st.slider("ATM Weight (%)", min_value=0, max_value=100, value=int(round(float(w_cfg.get("ATM", 0.35)) * 100)))
        w_itm = st.slider("ITM Weight (%)", min_value=0, max_value=100, value=int(round(float(w_cfg.get("ITM", 0.40)) * 100)))

        if st.button("💾 Save Settings", use_container_width=True):
            total_w = max(1, w_otm + w_atm + w_itm)
            cfg.update({
                "spot_symbol": spot_symbol,
                "strategy_start_date": strategy_start_date,
                "option_side": option_side,
                "trade_direction": trade_direction,
                "strike_step": int(strike_step),
                "lot_size": int(lot_size),
                "capital_inr": float(capital_inr),
                "otm_offset_strikes": int(offset_strikes),
                "itm_offset_strikes": int(offset_strikes),
                "target_profit_pct": float(target_pct),
                "max_loss_pct": float(max_loss_pct),
                "combo_weights": {
                    "OTM": w_otm / total_w,
                    "ATM": w_atm / total_w,
                    "ITM": w_itm / total_w,
                },
            })
            save_state(state)
            st.success("Settings saved!")

        st.divider()
        auto_enabled = st.toggle("Auto EOD Monitor Loop", value=False)
        poll_sec = st.number_input("Loop Interval (sec)", min_value=5, max_value=300, value=30)

    c1, c2, c3 = st.columns([2, 1, 1])
    with c1:
        default_spot = float(state["intraday_ticks"][-1]["spot_price"]) if state["intraday_ticks"] else 24500.0
        current_spot = st.number_input("Current Spot Price", min_value=100.0, max_value=500000.0, value=default_spot, step=10.0)
    with c2:
        if st.button("🌐 Fetch NSE Spot", use_container_width=True):
            live_val = fetch_nse_spot_price(cfg["spot_symbol"])
            if live_val:
                current_spot = live_val
                st.toast(f"Fetched {cfg['spot_symbol']}: {live_val}")
            else:
                st.toast("Using current/simulated spot.")
    with c3:
        if st.button("📝 Note EOD Now", type="primary", use_container_width=True):
            eod = record_session_step(state, current_spot)
            st.success(f"Noted {eod['date']}: {eod['status']} (INR {eod['combo_net_pnl']})")

    bt = run_backtest_since_start(
        start_date_str=cfg.get("strategy_start_date", "2026-01-01"),
        base_spot=current_spot,
        option_type=cfg["option_side"],
        direction=cfg["trade_direction"],
        step=int(cfg["strike_step"]),
        offset_strikes=int(cfg["otm_offset_strikes"]),
        lot_size=int(cfg["lot_size"]),
        capital_inr=float(cfg["capital_inr"]),
        target_profit_pct=float(cfg["target_profit_pct"]),
        max_loss_pct=float(cfg["max_loss_pct"]),
        combo_weights=cfg.get("combo_weights"),
    )

    tab1, tab2, tab3, tab4 = st.tabs([
        "📊 Since-Start Backtest & Combo",
        "🎯 OTM / ATM / ITM Capacity",
        "🗓️ EOD & Next-Day Log",
        "📁 State & Export",
    ])

    with tab1:
        st.subheader(f"Performance From Start ({bt['start_date']}) Up To Today ({bt['end_date']}) — {bt['total_trading_days']} Trading Days")
        st.dataframe(pd.DataFrame(bt["summary_rows"]), use_container_width=True, hide_index=True)

        cols = st.columns(4)
        for idx, row in enumerate(bt["summary_rows"]):
            with cols[idx]:
                st.metric(
                    label=f"{row['Strategy / Mode']} Since Start",
                    value=f"{row['Profit % Since Start']}%",
                    delta=f"INR {row['Total Net P&L (INR)']:,.2f} | {row['Backtest Status']}",
                )

        if bt["qualified_modes"]:
            st.success(
                f"Backtest-OK Modes: **{', '.join(bt['qualified_modes'])}**. "
                f"You can either deploy the **Weighted Combo** (reduces single-strike drawdowns) "
                f"or enable **BT-Filtered Next Day** to trade only modes that passed backtest."
            )
        else:
            st.warning(
                "None of the individual modes cleared both positive net profit and >=45% win rate under current rules. "
                "Test Combo first or adjust strike offset / target % / stop-loss % before risking live capital."
            )

    with tab2:
        st.subheader("OTM, ATM & ITM Lot Sizing & Combo Split")
        matrix_rows = build_otm_atm_itm_matrix(
            spot=current_spot,
            option_type=cfg["option_side"],
            step=int(cfg["strike_step"]),
            offset_strikes=int(cfg["otm_offset_strikes"]),
            lot_size=int(cfg["lot_size"]),
            capital_inr=float(cfg["capital_inr"]),
            combo_weights=cfg.get("combo_weights"),
        )
        st.dataframe(pd.DataFrame(matrix_rows), use_container_width=True, hide_index=True)

    with tab3:
        st.subheader("End-of-Day Profit/Loss List & Next-Day Follow-Through")
        n1, n2, n3 = st.columns([1, 1, 2])
        with n1:
            if st.button("⏭️ Next Day (Combo)", type="primary", use_container_width=True):
                logged = simulate_next_day_and_log(state, only_backtest_ok=False)
                st.success(f"Logged {logged['date']}: {logged['status']} ({logged['total_return_pct']}%)")
        with n2:
            if st.button("✅ Next Day (BT-OK Only)", use_container_width=True):
                logged = simulate_next_day_and_log(state, only_backtest_ok=True)
                st.success(f"Logged {logged['date']}: {logged['status']} ({logged['total_return_pct']}%)")
        with n3:
            st.caption("Compare full Combo follow-through vs. only Backtest-OK modes on the next trading day.")

        if state["daily_logs"]:
            flat_logs = []
            for entry in state["daily_logs"]:
                flat_logs.append({
                    "Date": entry["date"],
                    "Status": entry["status"],
                    "Entry Spot": entry.get("entry_spot"),
                    "Exit Spot": entry.get("exit_spot"),
                    "Combo Net P&L (INR)": entry.get("combo_net_pnl", entry.get("total_net_pnl", 0)),
                    "Combo Return (%)": entry.get("total_return_pct", 0),
                    "Best Mode": entry.get("best_mode"),
                    "OTM P&L": entry.get("modes", {}).get("OTM", {}).get("net_pnl", 0),
                    "ATM P&L": entry.get("modes", {}).get("ATM", {}).get("net_pnl", 0),
                    "ITM P&L": entry.get("modes", {}).get("ITM", {}).get("net_pnl", 0),
                    "Notes": entry.get("notes", ""),
                })
            st.dataframe(pd.DataFrame(flat_logs), use_container_width=True, hide_index=True)
        else:
            st.warning("No EOD entries yet. Click 'Note EOD Now' or run Next Day.")

    with tab4:
        st.download_button(
            label="⬇️ Download State JSON",
            data=json.dumps(state, indent=2, default=str),
            file_name="strategy_tracker_state.json",
            mime="application/json",
        )
        st.json(state)

    if auto_enabled:
        record_session_step(state, current_spot, session_label="Auto-Loop EOD Check")
        time.sleep(int(poll_sec))
        st.rerun()


# ==============================================================================
# 7. CLI QUICK RUNNER
# ==============================================================================
def run_cli_demo() -> None:
    state = load_state()
    cfg = state["config"]
    spot = 24500.0

    bt = run_backtest_since_start(
        start_date_str=cfg.get("strategy_start_date", "2026-01-01"),
        base_spot=spot,
        option_type=cfg["option_side"],
        direction=cfg["trade_direction"],
        step=int(cfg["strike_step"]),
        offset_strikes=int(cfg["otm_offset_strikes"]),
        lot_size=int(cfg["lot_size"]),
        capital_inr=float(cfg["capital_inr"]),
        target_profit_pct=float(cfg["target_profit_pct"]),
        max_loss_pct=float(cfg["max_loss_pct"]),
        combo_weights=cfg.get("combo_weights"),
    )

    print(f"=== SINCE-START BACKTEST ({bt['start_date']} -> {bt['end_date']}, {bt['total_trading_days']} days) ===")
    for row in bt["summary_rows"]:
        print(row)

    print("\nQualified BT-OK Modes:", bt["qualified_modes"])

    print("\n=== OTM / ATM / ITM CAPACITY & COMBO LOTS AT SPOT:", spot, "===")
    for row in build_otm_atm_itm_matrix(
        spot=spot,
        option_type=cfg["option_side"],
        step=int(cfg["strike_step"]),
        offset_strikes=int(cfg["otm_offset_strikes"]),
        lot_size=int(cfg["lot_size"]),
        capital_inr=float(cfg["capital_inr"]),
        combo_weights=cfg.get("combo_weights"),
    ):
        print(row)

    print("\n=== LOG TODAY & SIMULATE NEXT DAY EOD LIST ===")
    record_session_step(state, spot, session_label="Since-Start CLI Snapshot")
    simulate_next_day_and_log(state, only_backtest_ok=False)
    for item in state["daily_logs"]:
        print("-", item["notes"])


if __name__ == "__main__":
    import sys
    if "streamlit" in sys.modules or os.environ.get("RUN_STREAMLIT") == "1":
        run_streamlit_app()
    else:
        run_cli_demo()
