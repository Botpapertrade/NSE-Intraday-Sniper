import os
import json
import time
import math
import datetime as dt
from typing import List, Dict, Any, Optional, Tuple
import urllib.request

# ==============================================================================
# 1. CONFIGURATION & SAFE STATE MANAGEMENT
# ==============================================================================
DEFAULT_CONFIG: Dict[str, Any] = {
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
    "option_side": "CE",         # "CE", "PE", or "BOTH" (straddle/strangle-style combined side)
    "trade_direction": "BUY",    # "BUY" or "SELL"
    "strategy_start_date": "2026-01-01",
    "use_since_start": True,
    "hist_days": 30,
    "combo_weights": {
        "OTM": 0.25,
        "ATM": 0.35,
        "ITM": 0.40,
    },
    "auto_loop_seconds": 60,
    "state_file": "strategy_tracker_state.json",
}

STATE_FILE = DEFAULT_CONFIG["state_file"]


def _sanitize_config(raw_cfg: Any) -> Dict[str, Any]:
    """
    Safely normalizes config fields and prevents runtime errors from missing keys,
    zero/negative steps or lot sizes, invalid dates, or all-zero combo weights.
    """
    cfg = DEFAULT_CONFIG.copy()
    if isinstance(raw_cfg, dict):
        cfg.update(raw_cfg)

    cfg["strike_step"] = max(1, int(cfg.get("strike_step") or 50))
    cfg["lot_size"] = max(1, int(cfg.get("lot_size") or 75))
    cfg["capital_inr"] = max(1000.0, float(cfg.get("capital_inr") or 200000.0))
    cfg["max_loss_pct"] = max(0.05, float(cfg.get("max_loss_pct") if cfg.get("max_loss_pct") is not None else 1.5))
    cfg["target_profit_pct"] = max(0.05, float(cfg.get("target_profit_pct") if cfg.get("target_profit_pct") is not None else 3.0))
    cfg["otm_offset_strikes"] = max(1, int(cfg.get("otm_offset_strikes") or 2))
    cfg["itm_offset_strikes"] = max(1, int(cfg.get("itm_offset_strikes") or 2))

    opt_side = str(cfg.get("option_side") or "CE").upper().strip()
    cfg["option_side"] = opt_side if opt_side in ("CE", "PE", "BOTH") else "CE"

    direction = str(cfg.get("trade_direction") or "BUY").upper().strip()
    cfg["trade_direction"] = direction if direction in ("BUY", "SELL") else "BUY"

    cfg["hist_days"] = max(1, int(cfg.get("hist_days") or 30))
    cfg["auto_loop_seconds"] = max(5, int(cfg.get("auto_loop_seconds") or 60))

    # Validate date string
    start_str = str(cfg.get("strategy_start_date") or "2026-01-01").strip()
    try:
        dt.date.fromisoformat(start_str)
        cfg["strategy_start_date"] = start_str
    except Exception:
        cfg["strategy_start_date"] = "2026-01-01"

    # Normalize combo weights safely
    raw_weights = cfg.get("combo_weights")
    if not isinstance(raw_weights, dict):
        raw_weights = DEFAULT_CONFIG["combo_weights"]
    w_clean = {
        m: max(0.0, float(raw_weights.get(m, DEFAULT_CONFIG["combo_weights"][m]) or 0.0))
        for m in ["OTM", "ATM", "ITM"]
    }
    w_total = sum(w_clean.values())
    if w_total <= 0:
        w_clean = DEFAULT_CONFIG["combo_weights"].copy()
        w_total = 1.0
    cfg["combo_weights"] = {k: round(v / w_total, 6) for k, v in w_clean.items()}
    return cfg


def load_state(state_file: str = STATE_FILE) -> Dict[str, Any]:
    if os.path.exists(state_file):
        try:
            with open(state_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                cfg = _sanitize_config(data.get("config"))
                daily_logs = data.get("daily_logs") if isinstance(data.get("daily_logs"), list) else []
                intraday_ticks = data.get("intraday_ticks") if isinstance(data.get("intraday_ticks"), list) else []
                return {
                    "config": cfg,
                    "daily_logs": daily_logs,
                    "intraday_ticks": intraday_ticks,
                }
        except Exception:
            pass
    return {
        "config": _sanitize_config(DEFAULT_CONFIG),
        "daily_logs": [],
        "intraday_ticks": [],
    }


def save_state(state: Dict[str, Any], state_file: Optional[str] = None) -> None:
    target = state_file or state.get("config", {}).get("state_file") or STATE_FILE
    with open(target, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2, default=str)


# ==============================================================================
# 2. CALENDAR & DATE-AWARE MARKET PATHS ("SINCE START TO TODAY" + LAST N DAYS)
# ==============================================================================
def get_trading_days_since_start(start_date_str: str, end_date: Optional[dt.date] = None) -> List[dt.date]:
    end_dt = end_date or dt.date.today()
    try:
        start_dt = dt.date.fromisoformat(str(start_date_str))
    except Exception:
        start_dt = dt.date(2026, 1, 1)

    if start_dt > end_dt:
        start_dt = end_dt

    days: List[dt.date] = []
    cur = start_dt
    while cur <= end_dt:
        if cur.weekday() < 5:
            days.append(cur)
        cur += dt.timedelta(days=1)
    return days


def generate_day_path_for_date(
    trade_date: dt.date,
    day_seq_num: int,
    base_spot: float = 24500.0,
) -> Dict[str, Any]:
    safe_spot = max(50.0, float(base_spot or 24500.0))
    ordinal_seed = trade_date.toordinal()
    angle1 = ordinal_seed * 0.173 + day_seq_num * 0.31
    angle2 = ordinal_seed * 0.419 + day_seq_num * 0.77

    trend_pct = 3.5 * math.sin(day_seq_num * 0.045)
    open_spot = safe_spot * (1.0 + trend_pct / 100.0 + 0.003 * math.sin(angle1))
    intraday_drift_pct = 0.70 * math.sin(angle2) + 0.22 * math.cos(angle1 * 1.4)
    close_spot = max(10.0, open_spot * (1.0 + intraday_drift_pct / 100.0))
    high_spot = max(open_spot, close_spot) * (1.0 + 0.0025 * abs(math.cos(angle2)))
    low_spot = max(10.0, min(open_spot, close_spot) * (1.0 - 0.0025 * abs(math.sin(angle2))))

    return {
        "day_index": day_seq_num,
        "date": trade_date.isoformat(),
        "entry_spot": round(open_spot, 2),
        "high_spot": round(high_spot, 2),
        "low_spot": round(low_spot, 2),
        "exit_spot": round(close_spot, 2),
        "spot_change_pct": round(intraday_drift_pct, 2),
    }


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
                if str(item.get("index", "")).upper() == str(symbol).upper():
                    val = float(item["last"])
                    if val > 0:
                        return val
    except Exception:
        return None
    return None


# ==============================================================================
# 3. OPTION CHAIN & STRIKE SELECTION (OTM / ATM / ITM)
# ==============================================================================
def get_atm_strike(spot: float, step: int = 50) -> int:
    safe_step = max(1, int(step or 50))
    safe_spot = max(1.0, float(spot or 24500.0))
    return int(round(safe_spot / safe_step) * safe_step)


def select_strike_for_moneyness(
    spot: float,
    moneyness: str,
    option_type: str = "CE",
    step: int = 50,
    offset_strikes: int = 2,
) -> Dict[str, Any]:
    safe_step = max(1, int(step or 50))
    safe_offset = max(1, int(offset_strikes or 2))
    atm = get_atm_strike(spot, safe_step)
    m = str(moneyness or "ATM").upper().strip()
    opt = str(option_type or "CE").upper().strip()
    if opt not in ("CE", "PE"):
        opt = "CE"

    if m == "ATM":
        strike = atm
    elif m == "OTM":
        strike = (atm + safe_offset * safe_step) if opt == "CE" else (atm - safe_offset * safe_step)
    elif m == "ITM":
        strike = (atm - safe_offset * safe_step) if opt == "CE" else (atm + safe_offset * safe_step)
    else:
        strike = atm
        m = "ATM"

    strike = max(safe_step, int(strike))
    intrinsic = max(0.0, spot - strike) if opt == "CE" else max(0.0, strike - spot)
    distance_pts = abs(spot - strike)
    time_val = max(12.0, 115.0 - distance_pts * 0.35)
    est_premium = round(intrinsic + time_val, 2)

    return {
        "spot": round(float(spot), 2),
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
    safe_lot = max(1, int(lot_size or 75))
    safe_cap = max(1000.0, float(capital_inr or 200000.0))
    weights = combo_weights or {"OTM": 0.25, "ATM": 0.35, "ITM": 0.40}
    w_sum = sum(max(0.0, float(weights.get(m, 0.0))) for m in ["OTM", "ATM", "ITM"])
    if w_sum <= 0:
        weights = {"OTM": 0.25, "ATM": 0.35, "ITM": 0.40}
        w_sum = 1.0
    norm_w = {m: max(0.0, float(weights.get(m, 0.0))) / w_sum for m in ["OTM", "ATM", "ITM"]}

    eff_opt = "CE" if str(option_type).upper() == "BOTH" else str(option_type).upper()
    rows: List[Dict[str, Any]] = []

    for mode in ["OTM", "ATM", "ITM"]:
        info = select_strike_for_moneyness(
            spot=spot,
            moneyness=mode,
            option_type=eff_opt,
            step=step,
            offset_strikes=offset_strikes,
        )
        prem = max(1.0, float(info["est_premium"]))
        cost_per_lot = prem * safe_lot
        max_lots_single = max(1, int(safe_cap // cost_per_lot))
        w = norm_w[mode]
        combo_cap = safe_cap * w
        combo_lots = max(1, int(combo_cap // cost_per_lot)) if w > 0 else 0
        allocated_capital = round(cost_per_lot * max_lots_single, 2)
        delta = {"ITM": 0.72, "ATM": 0.50, "OTM": 0.28}[mode]

        rows.append({
            "Moneyness": mode,
            "Contract": f"{info['strike']} {eff_opt}",
            "ATM Strike": info["atm_strike"],
            "Spot": info["spot"],
            "Est. Premium (INR)": prem,
            "Lot Size": safe_lot,
            "Max Lots (Single Capital)": max_lots_single,
            "Combo Weight (%)": round(w * 100.0, 1),
            "Combo Lots": combo_lots,
            "Capital Used (INR)": allocated_capital,
            "Approx. Delta": delta,
        })
    return rows


# ==============================================================================
# 4. COMBINED SIMULATION ENGINE (SINGLE LEG + BOTH CE/PE + SINCE-START BACKTEST)
# ==============================================================================
def _simulate_single_leg(
    day_path: Dict[str, Any],
    moneyness: str,
    leg_option_type: str,
    direction: str,
    step: int,
    offset_strikes: int,
    lot_size: int,
    capital_inr: float,
    target_profit_pct: float,
    max_loss_pct: float,
) -> Dict[str, Any]:
    entry_spot = float(day_path["entry_spot"])
    exit_spot = float(day_path["exit_spot"])
    opt = "PE" if str(leg_option_type).upper() == "PE" else "CE"
    dir_u = "SELL" if str(direction).upper() == "SELL" else "BUY"

    spot_move_pts = (exit_spot - entry_spot) if opt == "CE" else (entry_spot - exit_spot)
    strike_info = select_strike_for_moneyness(
        spot=entry_spot,
        moneyness=moneyness,
        option_type=opt,
        step=step,
        offset_strikes=offset_strikes,
    )
    entry_prem = max(1.0, float(strike_info["est_premium"]))
    delta = {"ITM": 0.72, "ATM": 0.50, "OTM": 0.28}[str(moneyness).upper()]

    raw_prem_change = spot_move_pts * delta
    if dir_u == "SELL":
        raw_prem_change = -raw_prem_change

    theta_drag = {"ITM": 1.5, "ATM": 3.5, "OTM": 5.0}[str(moneyness).upper()]
    net_prem_change = (raw_prem_change - theta_drag) if dir_u == "BUY" else (raw_prem_change + theta_drag)

    exit_prem = max(1.0, round(entry_prem + net_prem_change, 2))
    if dir_u == "BUY":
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

    safe_lot = max(1, int(lot_size or 75))
    safe_cap = max(1000.0, float(capital_inr or 200000.0))
    cost_per_lot = entry_prem * safe_lot
    lots = max(1, int(safe_cap // cost_per_lot))
    deployed_capital = cost_per_lot * lots
    gross_pnl = deployed_capital * (realized_pct / 100.0)
    est_charges = 80.0 * lots
    net_pnl = round(gross_pnl - est_charges, 2)
    net_return_pct_on_capital = round((net_pnl / safe_cap) * 100.0, 2)

    return {
        "date": day_path["date"],
        "moneyness": str(moneyness).upper(),
        "strike": strike_info["strike"],
        "option_type": opt,
        "direction": dir_u,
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
    """
    Supports CE, PE, or BOTH (averages 50/50 split of CE and PE legs on `capital_inr`).
    """
    opt_u = str(option_type or "CE").upper().strip()
    if opt_u == "BOTH":
        ce_leg = _simulate_single_leg(
            day_path=day_path,
            moneyness=moneyness,
            leg_option_type="CE",
            direction=direction,
            step=step,
            offset_strikes=offset_strikes,
            lot_size=lot_size,
            capital_inr=capital_inr * 0.5,
            target_profit_pct=target_profit_pct,
            max_loss_pct=max_loss_pct,
        )
        pe_leg = _simulate_single_leg(
            day_path=day_path,
            moneyness=moneyness,
            leg_option_type="PE",
            direction=direction,
            step=step,
            offset_strikes=offset_strikes,
            lot_size=lot_size,
            capital_inr=capital_inr * 0.5,
            target_profit_pct=target_profit_pct,
            max_loss_pct=max_loss_pct,
        )
        net_pnl = round(ce_leg["net_pnl"] + pe_leg["net_pnl"], 2)
        safe_cap = max(1000.0, float(capital_inr or 200000.0))
        return_pct_cap = round((net_pnl / safe_cap) * 100.0, 2)
        return {
            "date": day_path["date"],
            "moneyness": str(moneyness).upper(),
            "strike": f"{ce_leg['strike']}CE/{pe_leg['strike']}PE",
            "option_type": "BOTH",
            "direction": direction.upper(),
            "entry_spot": day_path["entry_spot"],
            "exit_spot": day_path["exit_spot"],
            "entry_prem": round((ce_leg["entry_prem"] + pe_leg["entry_prem"]) / 2.0, 2),
            "exit_prem": round((ce_leg["exit_prem"] + pe_leg["exit_prem"]) / 2.0, 2),
            "lots": ce_leg["lots"] + pe_leg["lots"],
            "deployed_capital": round(ce_leg["deployed_capital"] + pe_leg["deployed_capital"], 2),
            "gross_pnl": round(ce_leg["gross_pnl"] + pe_leg["gross_pnl"], 2),
            "est_charges": round(ce_leg["est_charges"] + pe_leg["est_charges"], 2),
            "net_pnl": net_pnl,
            "return_pct_on_trade": round((ce_leg["return_pct_on_trade"] + pe_leg["return_pct_on_trade"]) / 2.0, 2),
            "return_pct_on_capital": return_pct_cap,
            "is_profit": net_pnl > 0,
            "exit_reason": f"CE:{ce_leg['exit_reason']} | PE:{pe_leg['exit_reason']}",
        }

    return _simulate_single_leg(
        day_path=day_path,
        moneyness=moneyness,
        leg_option_type=opt_u,
        direction=direction,
        step=step,
        offset_strikes=offset_strikes,
        lot_size=lot_size,
        capital_inr=capital_inr,
        target_profit_pct=target_profit_pct,
        max_loss_pct=max_loss_pct,
    )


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
    weights = combo_weights or {"OTM": 0.25, "ATM": 0.35, "ITM": 0.40}
    w_sum = sum(max(0.0, float(weights.get(m, 0.0))) for m in ["OTM", "ATM", "ITM"])
    if w_sum <= 0:
        weights = {"OTM": 0.25, "ATM": 0.35, "ITM": 0.40}
        w_sum = 1.0
    norm_weights = {m: max(0.0, float(weights.get(m, 0.0))) / w_sum for m in ["OTM", "ATM", "ITM"]}

    trading_dates = get_trading_days_since_start(start_date_str, end_date)
    if not trading_dates:
        today_dt = end_date or dt.date.today()
        trading_dates = [today_dt - dt.timedelta(days=i) for i in range(max(1, int(fallback_days)), 0, -1)]

    safe_cap = max(1000.0, float(capital_inr or 200000.0))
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
                capital_inr=safe_cap,
                target_profit_pct=target_profit_pct,
                max_loss_pct=max_loss_pct,
            )
            per_mode_trades[m].append(tr)
            day_mode_map[m] = tr

        combo_net_pnl = 0.0
        for m in modes:
            tr = day_mode_map[m]
            mode_cap = safe_cap * norm_weights[m]
            combo_net_pnl += (tr["net_pnl"] / safe_cap) * mode_cap

        combo_net_pnl = round(combo_net_pnl, 2)
        combo_ret_pct = round((combo_net_pnl / safe_cap) * 100.0, 2)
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
        total_return_pct = round((total_net_pnl / safe_cap) * 100.0, 2)
        avg_daily_pct = round(sum(t["return_pct_on_capital"] for t in trades) / max(1, len(trades)), 2)
        win_rate_pct = round((win_count / max(1, len(trades))) * 100.0, 1)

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
    combo_total_pct = round((combo_total_pnl / safe_cap) * 100.0, 2)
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
# 5. AUTOMATED DAILY NOTE-TAKER & EOD LOGGER
# ==============================================================================
def build_eod_summary_for_date(state: Dict[str, Any], target_date: str) -> Dict[str, Any]:
    cfg = _sanitize_config(state.get("config"))
    ticks = [t for t in state.get("intraday_ticks", []) if t.get("date") == target_date]
    if not ticks:
        return {
            "date": target_date,
            "status": "NO_TICKS",
            "combo_net_pnl": 0.0,
            "total_net_pnl": 0.0,
            "total_return_pct": 0.0,
            "is_profit": False,
            "modes": {},
            "notes": "No ticks recorded yet.",
        }

    latest = ticks[-1]
    norm_w = cfg["combo_weights"]
    cap = cfg["capital_inr"]

    modes_summary: Dict[str, Any] = {}
    equal_sum_pnl = 0.0
    combo_weighted_pnl = 0.0

    for m, res in latest.get("results", {}).items():
        net_p = float(res.get("net_pnl", 0.0))
        modes_summary[m] = {
            "strike": res.get("strike"),
            "entry_prem": res.get("entry_prem"),
            "exit_prem": res.get("exit_prem"),
            "net_pnl": net_p,
            "return_pct_on_capital": res.get("return_pct_on_capital", 0.0),
            "is_profit": bool(res.get("is_profit", net_p > 0)),
            "exit_reason": res.get("exit_reason", "SNAPSHOT"),
        }
        equal_sum_pnl += net_p
        combo_weighted_pnl += (net_p / cap) * (cap * norm_w.get(m, 1.0 / 3.0))

    equal_sum_pnl = round(equal_sum_pnl, 2)
    combo_weighted_pnl = round(combo_weighted_pnl, 2)
    combo_return_pct = round((combo_weighted_pnl / cap) * 100.0, 2)
    is_profit = combo_weighted_pnl > 0

    best_mode = max(modes_summary.items(), key=lambda kv: kv[1]["net_pnl"])[0] if modes_summary else "ATM"
    worst_mode = min(modes_summary.items(), key=lambda kv: kv[1]["net_pnl"])[0] if modes_summary else "OTM"
    status_str = "PROFIT" if is_profit else "LOSS"

    note = (
        f"EOD {target_date}: Spot {latest.get('entry_spot')} -> {latest.get('spot_price')} | "
        f"Combo {status_str} INR {combo_weighted_pnl} ({combo_return_pct}%) | Best: {best_mode}"
    )

    return {
        "date": target_date,
        "status": status_str,
        "entry_spot": latest.get("entry_spot"),
        "exit_spot": latest.get("spot_price"),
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
    cfg = _sanitize_config(state.get("config"))
    state["config"] = cfg
    safe_spot = max(50.0, float(spot_price or 24500.0))

    today_str = dt.date.today().isoformat()
    now_str = dt.datetime.now().strftime("%H:%M:%S")
    label = session_label or f"Check @ {now_str}"

    today_ticks = [t for t in state.get("intraday_ticks", []) if t.get("date") == today_str]
    entry_spot = float(today_ticks[0]["spot_price"]) if today_ticks else safe_spot

    day_path = {
        "day_index": len(state.get("daily_logs", [])) + 1,
        "date": today_str,
        "entry_spot": entry_spot,
        "high_spot": max(entry_spot, safe_spot),
        "low_spot": min(entry_spot, safe_spot),
        "exit_spot": safe_spot,
        "spot_change_pct": round(((safe_spot - entry_spot) / max(1.0, entry_spot)) * 100.0, 2),
    }

    mode_results = {}
    for m in ["OTM", "ATM", "ITM"]:
        mode_results[m] = simulate_trade_for_day(
            day_path=day_path,
            moneyness=m,
            option_type=cfg["option_side"],
            direction=cfg["trade_direction"],
            step=cfg["strike_step"],
            offset_strikes=cfg["otm_offset_strikes"],
            lot_size=cfg["lot_size"],
            capital_inr=cfg["capital_inr"],
            target_profit_pct=cfg["target_profit_pct"],
            max_loss_pct=cfg["max_loss_pct"],
        )

    state.setdefault("intraday_ticks", []).append({
        "date": today_str,
        "time": now_str,
        "label": label,
        "spot_price": round(safe_spot, 2),
        "entry_spot": round(entry_spot, 2),
        "results": mode_results,
    })

    eod_record = build_eod_summary_for_date(state, today_str)
    logs = state.setdefault("daily_logs", [])
    existing_idx = next((i for i, x in enumerate(logs) if x.get("date") == today_str), None)
    if existing_idx is not None:
        logs[existing_idx] = eod_record
    else:
        logs.append(eod_record)

    save_state(state)
    return eod_record


def simulate_next_day_and_log(state: Dict[str, Any], only_backtest_ok: bool = False) -> Dict[str, Any]:
    cfg = _sanitize_config(state.get("config"))
    state["config"] = cfg
    logs = state.setdefault("daily_logs", [])
    next_day_num = len(logs) + 1
    base_spot = float(state["intraday_ticks"][-1]["spot_price"]) if state.get("intraday_ticks") else 24500.0

    if logs:
        try:
            last_dt = dt.date.fromisoformat(str(logs[-1]["date"]))
            next_dt = last_dt + dt.timedelta(days=1)
        except Exception:
            next_dt = dt.date.today() + dt.timedelta(days=1)
        while next_dt.weekday() >= 5:
            next_dt += dt.timedelta(days=1)
    else:
        next_dt = dt.date.today() + dt.timedelta(days=1)
        while next_dt.weekday() >= 5:
            next_dt += dt.timedelta(days=1)

    day_path = generate_day_path_for_date(trade_date=next_dt, day_seq_num=next_day_num + 250, base_spot=base_spot)

    bt = run_backtest_since_start(
        start_date_str=cfg["strategy_start_date"],
        base_spot=base_spot,
        option_type=cfg["option_side"],
        direction=cfg["trade_direction"],
        step=cfg["strike_step"],
        offset_strikes=cfg["otm_offset_strikes"],
        lot_size=cfg["lot_size"],
        capital_inr=cfg["capital_inr"],
        target_profit_pct=cfg["target_profit_pct"],
        max_loss_pct=cfg["max_loss_pct"],
        combo_weights=cfg["combo_weights"],
    )

    active_modes = bt["qualified_modes"] if (only_backtest_ok and bt["qualified_modes"]) else ["OTM", "ATM", "ITM"]
    weights = cfg["combo_weights"]
    w_sum = sum(max(0.0, float(weights.get(m, 0.0))) for m in active_modes)
    if w_sum <= 0:
        norm_w = {m: 1.0 / len(active_modes) for m in active_modes}
    else:
        norm_w = {m: max(0.0, float(weights.get(m, 0.0))) / w_sum for m in active_modes}

    cap = cfg["capital_inr"]
    mode_results: Dict[str, Any] = {}
    equal_sum_pnl = 0.0
    combo_pnl = 0.0

    for m in ["OTM", "ATM", "ITM"]:
        res = simulate_trade_for_day(
            day_path=day_path,
            moneyness=m,
            option_type=cfg["option_side"],
            direction=cfg["trade_direction"],
            step=cfg["strike_step"],
            offset_strikes=cfg["otm_offset_strikes"],
            lot_size=cfg["lot_size"],
            capital_inr=cap,
            target_profit_pct=cfg["target_profit_pct"],
            max_loss_pct=cfg["max_loss_pct"],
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
            combo_pnl += (res["net_pnl"] / cap) * (cap * norm_w.get(m, 1.0 / len(active_modes)))

    equal_sum_pnl = round(equal_sum_pnl, 2)
    combo_pnl = round(combo_pnl, 2)
    combo_return_pct = round((combo_pnl / cap) * 100.0, 2)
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

    idx = next((i for i, x in enumerate(logs) if x.get("date") == eod_entry["date"]), None)
    if idx is not None:
        logs[idx] = eod_entry
    else:
        logs.append(eod_entry)

    save_state(state)
    return eod_entry


# ==============================================================================
# 6. STREAMLIT WEB APP UI
# ==============================================================================
def run_streamlit_app() -> None:
    import streamlit as st
    import pandas as pd

    st.set_page_config(
        page_title="Combined OTM / ATM / ITM Strategy & EOD Tracker",
        page_icon="📈",
        layout="wide",
    )

    if "app_state" not in st.session_state:
        st.session_state.app_state = load_state()

    state = st.session_state.app_state
    cfg = _sanitize_config(state.get("config"))
    state["config"] = cfg

    st.title("📈 Combined Strategy Combo, Since-Start Backtest & EOD Logger")
    st.caption(
        "Combines OTM + ATM + ITM strategy weights, evaluates performance from strategy start date to today, "
        "filters backtest-OK modes, and automatically logs daily & next-day EOD profits/losses."
    )

    with st.sidebar:
        st.header("⚙️ Combined Strategy Settings")
        spot_symbol = st.text_input("Index / Symbol", value=cfg["spot_symbol"])
        strategy_start_date = st.text_input("Strategy Start Date (YYYY-MM-DD)", value=cfg["strategy_start_date"])

        opt_choices = ["CE", "PE", "BOTH"]
        opt_idx = opt_choices.index(cfg["option_side"]) if cfg["option_side"] in opt_choices else 0
        option_side = st.selectbox("Option Type", opt_choices, index=opt_idx)

        dir_choices = ["BUY", "SELL"]
        dir_idx = dir_choices.index(cfg["trade_direction"]) if cfg["trade_direction"] in dir_choices else 0
        trade_direction = st.selectbox("Direction", dir_choices, index=dir_idx)

        strike_step = st.number_input("Strike Step", min_value=1, max_value=1000, value=int(cfg["strike_step"]), step=10)
        lot_size = st.number_input("Lot Size", min_value=1, max_value=10000, value=int(cfg["lot_size"]), step=1)
        capital_inr = st.number_input("Total Capital (INR)", min_value=1000.0, max_value=50000000.0, value=float(cfg["capital_inr"]), step=10000.0)
        offset_strikes = st.slider("OTM / ITM Strike Offset", min_value=1, max_value=15, value=int(cfg["otm_offset_strikes"]))
        target_pct = st.number_input("Target Profit (%)", min_value=0.05, max_value=200.0, value=float(cfg["target_profit_pct"]), step=0.5)
        max_loss_pct = st.number_input("Max Loss (%)", min_value=0.05, max_value=100.0, value=float(cfg["max_loss_pct"]), step=0.5)

        st.subheader("⚖️ Combo Weights (%)")
        w_cfg = cfg["combo_weights"]
        w_otm = st.slider("OTM Weight (%)", min_value=0, max_value=100, value=int(round(float(w_cfg["OTM"]) * 100)))
        w_atm = st.slider("ATM Weight (%)", min_value=0, max_value=100, value=int(round(float(w_cfg["ATM"]) * 100)))
        w_itm = st.slider("ITM Weight (%)", min_value=0, max_value=100, value=int(round(float(w_cfg["ITM"]) * 100)))

        if st.button("💾 Save Combined Settings", use_container_width=True):
            total_w = w_otm + w_atm + w_itm
            if total_w <= 0:
                w_otm, w_atm, w_itm = 25, 35, 40
                total_w = 100
            updated = _sanitize_config({
                **cfg,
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
            state["config"] = updated
            cfg = updated
            save_state(state)
            st.success("Combined settings saved safely!")

        st.divider()
        auto_enabled = st.toggle("Auto EOD Monitor Loop", value=False)
        poll_sec = st.number_input("Loop Interval (sec)", min_value=5, max_value=600, value=int(cfg["auto_loop_seconds"]))

    c1, c2, c3 = st.columns([2, 1, 1])
    with c1:
        default_spot = float(state["intraday_ticks"][-1]["spot_price"]) if state.get("intraday_ticks") else 24500.0
        current_spot = st.number_input("Current Spot Price", min_value=50.0, max_value=500000.0, value=default_spot, step=10.0)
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
        start_date_str=cfg["strategy_start_date"],
        base_spot=current_spot,
        option_type=cfg["option_side"],
        direction=cfg["trade_direction"],
        step=cfg["strike_step"],
        offset_strikes=cfg["otm_offset_strikes"],
        lot_size=cfg["lot_size"],
        capital_inr=cfg["capital_inr"],
        target_profit_pct=cfg["target_profit_pct"],
        max_loss_pct=cfg["max_loss_pct"],
        combo_weights=cfg["combo_weights"],
    )

    tab1, tab2, tab3, tab4 = st.tabs([
        "📊 Since-Start Backtest & Combo",
        "🎯 OTM / ATM / ITM Capacity",
        "🗓️ EOD & Next-Day Log",
        "📁 State & Export",
    ])

    with tab1:
        st.subheader(
            f"Since-Start Backtest ({bt['start_date']} -> {bt['end_date']}, {bt['total_trading_days']} Days)"
        )
        st.dataframe(pd.DataFrame(bt["summary_rows"]), use_container_width=True, hide_index=True)

        cols = st.columns(4)
        for idx, row in enumerate(bt["summary_rows"]):
            with cols[idx]:
                st.metric(
                    label=f"{row['Strategy / Mode']}",
                    value=f"{row['Profit % Since Start']}%",
                    delta=f"INR {row['Total Net P&L (INR)']:,.2f} | {row['Backtest Status']}",
                )

        if bt["qualified_modes"]:
            st.success(
                f"Backtest-OK Modes: **{', '.join(bt['qualified_modes'])}**. "
                "Use Combo with tuned weights or run Next Day (BT-OK Only) to focus on backtest-passing modes."
            )
        else:
            st.warning(
                "No individual mode cleared both positive net profit and >=45% win rate under current rules. "
                "Adjust weights, option side (CE/PE/BOTH), direction (BUY/SELL), or target/stop-loss %."
            )

    with tab2:
        st.subheader("OTM, ATM & ITM Capacity & Combo Lot Allocation")
        matrix_rows = build_otm_atm_itm_matrix(
            spot=current_spot,
            option_type=cfg["option_side"],
            step=cfg["strike_step"],
            offset_strikes=cfg["otm_offset_strikes"],
            lot_size=cfg["lot_size"],
            capital_inr=cfg["capital_inr"],
            combo_weights=cfg["combo_weights"],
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
            st.caption("Logs next-day strategy results automatically into your EOD list.")

        logs = state.get("daily_logs", [])
        if logs:
            flat_logs = []
            for entry in logs:
                flat_logs.append({
                    "Date": entry.get("date"),
                    "Status": entry.get("status"),
                    "Entry Spot": entry.get("entry_spot"),
                    "Exit Spot": entry.get("exit_spot"),
                    "Combo Net P&L (INR)": entry.get("combo_net_pnl", entry.get("total_net_pnl", 0.0)),
                    "Total Return (%)": entry.get("total_return_pct", 0.0),
                    "Best Mode": entry.get("best_mode"),
                    "OTM P&L": entry.get("modes", {}).get("OTM", {}).get("net_pnl", 0.0),
                    "ATM P&L": entry.get("modes", {}).get("ATM", {}).get("net_pnl", 0.0),
                    "ITM P&L": entry.get("modes", {}).get("ITM", {}).get("net_pnl", 0.0),
                    "Notes": entry.get("notes", ""),
                })
            st.dataframe(pd.DataFrame(flat_logs), use_container_width=True, hide_index=True)
        else:
            st.warning("No EOD records yet. Click 'Note EOD Now' or run Next Day.")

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
# 7. COMBINED CLI VERIFICATION & RUNNER
# ==============================================================================
def run_cli_demo() -> None:
    state = load_state()
    cfg = _sanitize_config(state.get("config"))
    spot = 24500.0

    # 1. Verify Since-Start Backtest + Combo across CE, PE, and BOTH
    for side in ["CE", "PE", "BOTH"]:
        bt = run_backtest_since_start(
            start_date_str=cfg["strategy_start_date"],
            base_spot=spot,
            option_type=side,
            direction=cfg["trade_direction"],
            step=cfg["strike_step"],
            offset_strikes=cfg["otm_offset_strikes"],
            lot_size=cfg["lot_size"],
            capital_inr=cfg["capital_inr"],
            target_profit_pct=cfg["target_profit_pct"],
            max_loss_pct=cfg["max_loss_pct"],
            combo_weights=cfg["combo_weights"],
        )
        combo_row = [r for r in bt["summary_rows"] if "COMBO" in r["Strategy / Mode"]][0]
        print(
            f"[Side={side}] Days={bt['total_trading_days']} | "
            f"Combo P&L=INR {combo_row['Total Net P&L (INR)']} ({combo_row['Profit % Since Start']}%) | "
            f"BT-OK={bt['qualified_modes']}"
        )

    # 2. Verify OTM / ATM / ITM capacity table
    matrix = build_otm_atm_itm_matrix(
        spot=spot,
        option_type=cfg["option_side"],
        step=cfg["strike_step"],
        offset_strikes=cfg["otm_offset_strikes"],
        lot_size=cfg["lot_size"],
        capital_inr=cfg["capital_inr"],
        combo_weights=cfg["combo_weights"],
    )
    assert len(matrix) == 3, "Expected OTM, ATM, ITM rows"

    # 3. Verify EOD snapshot + Next-Day follow-through logging
    record_session_step(state, spot, session_label="Combined CLI Check")
    simulate_next_day_and_log(state, only_backtest_ok=False)
    simulate_next_day_and_log(state, only_backtest_ok=True)

    print("\n=== COMBINED EOD LOG LIST ===")
    for item in state["daily_logs"]:
        print("-", item["notes"])


if __name__ == "__main__":
    import sys
    if "streamlit" in sys.modules or os.environ.get("RUN_STREAMLIT") == "1":
        run_streamlit_app()
    else:
        run_cli_demo()
