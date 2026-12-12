from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

IST = ZoneInfo("Asia/Kolkata")
STATE_DIR = Path("trading_state")


@dataclass
class TradeRecord:
    symbol: str
    strategy_id: str
    tier: int
    side: str
    entry_price: float
    exit_price: float
    qty: int
    entry_time: str
    exit_time: str
    pnl_rs: float
    pnl_pct: float
    reason: str


@dataclass
class TierLedger:
    tier: int
    cash: float
    bought_value: float = 0.0
    gross_profit: float = 0.0
    total_loss: float = 0.0
    net_pnl: float = 0.0
    win_count: int = 0
    loss_count: int = 0
    trades: List[TradeRecord] = field(default_factory=list)


def get_15m_opening_range(df_5m: pd.DataFrame, trade_date: datetime.date) -> Optional[Tuple[float, float]]:
    """
    Extracts the 09:15 to 09:30 IST opening range high and low even if
    the app or strategy check is started after 10:00 AM IST.
    """
    if df_5m.empty:
        return None

    idx = pd.to_datetime(df_5m.index)
    if idx.tzinfo is None:
        idx = idx.tz_localize(IST)
    else:
        idx = idx.tz_convert(IST)

    work = df_5m.copy()
    work.index = idx

    start_dt = datetime.combine(trade_date, datetime.min.time()).replace(
        hour=9, minute=15, tzinfo=IST
    )
    end_dt = datetime.combine(trade_date, datetime.min.time()).replace(
        hour=9, minute=30, tzinfo=IST
    )

    orb_slice = work[(work.index >= start_dt) & (work.index < end_dt)]
    if orb_slice.empty:
        return None

    orb_high = float(orb_slice["High"].max())
    orb_low = float(orb_slice["Low"].min())
    if orb_high <= orb_low:
        return None
    return orb_high, orb_low


def get_1h_sr_levels(df_5m: pd.DataFrame, trade_date: datetime.date) -> Optional[Tuple[float, float]]:
    """
    Optional 1-hour (09:15 to 10:15 IST) support/resistance filter or target zone.
    """
    if df_5m.empty:
        return None

    idx = pd.to_datetime(df_5m.index)
    if idx.tzinfo is None:
        idx = idx.tz_localize(IST)
    else:
        idx = idx.tz_convert(IST)

    work = df_5m.copy()
    work.index = idx

    start_dt = datetime.combine(trade_date, datetime.min.time()).replace(
        hour=9, minute=15, tzinfo=IST
    )
    end_dt = datetime.combine(trade_date, datetime.min.time()).replace(
        hour=10, minute=15, tzinfo=IST
    )

    h1_slice = work[(work.index >= start_dt) & (work.index < end_dt)]
    if h1_slice.empty:
        return None

    return float(h1_slice["Low"].min()), float(h1_slice["High"].max())


def is_fake_breakout_consolidating(
    post_orb_5m: pd.DataFrame,
    level: float,
    direction: str,
    lookback: int = 3,
    min_range_ratio: float = 0.0025,
) -> bool:
    """
    Detects fake breakouts where price crosses/touches a level and then
    consolidates tightly without sustained follow-through.
    """
    if len(post_orb_5m) < lookback:
        return False

    recent = post_orb_5m.tail(lookback)
    high_max = float(recent["High"].max())
    low_min = float(recent["Low"].min())
    last_close = float(recent["Close"].iloc[-1])

    tight_range = ((high_max - low_min) / max(last_close, 1e-6)) < min_range_ratio
    if direction == "BUY":
        swept_above = float(recent["High"].max()) > level
        reverted_or_stalled = last_close <= level or tight_range
        return swept_above and reverted_or_stalled
    else:
        swept_below = float(recent["Low"].min()) < level
        reverted_or_stalled = last_close >= level or tight_range
        return swept_below and reverted_or_stalled


def evaluate_orb_5m_signal(
    df_5m: pd.DataFrame,
    trade_date: datetime.date,
    use_1h_sr_filter: bool = True,
    rr_ratio: float = 2.0,
) -> Optional[Dict[str, object]]:
    """
    Evaluates the 15-min ORB (09:15-09:30 IST) with 5-min execution:
      - High breakout with 5m candle close -> BUY
      - Low breakdown with 5m candle close -> SELL
      - Filters out fake breakout consolidation
      - Optional 1-hour (09:15-10:15 IST) S/R zone check for target/caution
    """
    orb = get_15m_opening_range(df_5m, trade_date)
    if orb is None:
        return None

    orb_high, orb_low = orb
    orb_mid = (orb_high + orb_low) / 2.0

    idx = pd.to_datetime(df_5m.index)
    if idx.tzinfo is None:
        idx = idx.tz_localize(IST)
    else:
        idx = idx.tz_convert(IST)

    work = df_5m.copy()
    work.index = idx

    start_930 = datetime.combine(trade_date, datetime.min.time()).replace(
        hour=9, minute=30, tzinfo=IST
    )
    end_1515 = datetime.combine(trade_date, datetime.min.time()).replace(
        hour=15, minute=15, tzinfo=IST
    )

    session_df = work[(work.index >= start_930) & (work.index <= end_1515)]
    if session_df.empty:
        return None

    h1_sr = get_1h_sr_levels(df_5m, trade_date) if use_1h_sr_filter else None

    for i in range(len(session_df)):
        row = session_df.iloc[i]
        ts = session_df.index[i]
        close_px = float(row["Close"])
        history_up_to_now = session_df.iloc[: i + 1]

        # Bullish breakout: 5m candle closes above 15m ORB High
        if close_px > orb_high:
            if is_fake_breakout_consolidating(history_up_to_now, orb_high, "BUY"):
                continue
            stop_loss = max(orb_low, orb_mid)
            risk = max(close_px - stop_loss, 1e-4)
            target = close_px + risk * rr_ratio

            sr_caution = False
            if h1_sr is not None:
                _, h1_high = h1_sr
                if close_px < h1_high <= target:
                    target = h1_high
                    sr_caution = True

            return {
                "signal": "BUY",
                "entry_price": round(close_px, 2),
                "stop_loss": round(stop_loss, 2),
                "target": round(target, 2),
                "orb_high": round(orb_high, 2),
                "orb_low": round(orb_low, 2),
                "signal_time": ts.isoformat(),
                "1h_sr_adjusted": sr_caution,
            }

        # Bearish breakdown: 5m candle closes below 15m ORB Low
        if close_px < orb_low:
            if is_fake_breakout_consolidating(history_up_to_now, orb_low, "SELL"):
                continue
            stop_loss = min(orb_high, orb_mid)
            risk = max(stop_loss - close_px, 1e-4)
            target = close_px - risk * rr_ratio

            sr_caution = False
            if h1_sr is not None:
                h1_low, _ = h1_sr
                if target < h1_low < close_px:
                    target = h1_low
                    sr_caution = True

            return {
                "signal": "SELL",
                "entry_price": round(close_px, 2),
                "stop_loss": round(stop_loss, 2),
                "target": round(target, 2),
                "orb_high": round(orb_high, 2),
                "orb_low": round(orb_low, 2),
                "signal_time": ts.isoformat(),
                "1h_sr_adjusted": sr_caution,
            }

    return None


def strategy_shoulder_ict(df: pd.DataFrame) -> pd.Series:
    """
    Unified #22 Strategy: Shoulder structure + Liquidity Sweep + MSS + FVG/OB retest.
    Returns +1 for bullish setup, -1 for bearish setup, 0 for no signal.
    """
    n = len(df)
    signals = np.zeros(n, dtype=int)
    if n < 25:
        return pd.Series(signals, index=df.index)

    highs = df["High"].to_numpy(dtype=float)
    lows = df["Low"].to_numpy(dtype=float)
    closes = df["Close"].to_numpy(dtype=float)
    opens = df["Open"].to_numpy(dtype=float)

    for i in range(15, n - 1):
        # Bullish: Inverse shoulder sweep below prior swing low, MSS, and FVG/OB retest
        prev_low_1 = np.min(lows[i - 15 : i - 8])
        prev_low_2 = np.min(lows[i - 8 : i - 3])
        left_shoulder_high = np.max(highs[i - 12 : i - 6])

        swept_low = lows[i - 2] < prev_low_1 and closes[i - 2] > prev_low_1
        mss_bull = closes[i - 1] > left_shoulder_high
        fvg_bull = i >= 3 and lows[i - 1] > highs[i - 3]
        ob_retest_bull = closes[i] >= prev_low_2 and (
            fvg_bull or closes[i - 2] < opens[i - 2]
        )

        if swept_low and mss_bull and ob_retest_bull:
            signals[i] = 1
            continue

        # Bearish: Shoulder sweep above prior swing high, MSS, and FVG/OB retest
        prev_high_1 = np.max(highs[i - 15 : i - 8])
        prev_high_2 = np.max(highs[i - 8 : i - 3])
        left_shoulder_low = np.min(lows[i - 12 : i - 6])

        swept_high = highs[i - 2] > prev_high_1 and closes[i - 2] < prev_high_1
        mss_bear = closes[i - 1] < left_shoulder_low
        fvg_bear = i >= 3 and highs[i - 1] < lows[i - 3]
        ob_retest_bear = closes[i] <= prev_high_2 and (
            fvg_bear or closes[i - 2] > opens[i - 2]
        )

        if swept_high and mss_bear and ob_retest_bear:
            signals[i] = -1

    return pd.Series(signals, index=df.index)


def get_strategy_library() -> Dict[str, callable]:
    """
    Returns 23 strategies: 21 baseline/momentum/mean-reversion/structure strategies
    + #22 Shoulder & ICT + #23 15m ORB with 5m Execution & Fakeout Filter.
    """
    library: Dict[str, callable] = {}

    for k in range(1, 22):
        def _make_base_strat(idx_k: int):
            span_fast = 5 + idx_k
            span_slow = 15 + idx_k * 2

            def _strat(df: pd.DataFrame) -> pd.Series:
                c = df["Close"].astype(float)
                ema_f = c.ewm(span=span_fast, adjust=False).mean()
                ema_s = c.ewm(span=span_slow, adjust=False).mean()
                sig = pd.Series(0, index=df.index, dtype=int)
                sig[ema_f > ema_s] = 1
                sig[ema_f < ema_s] = -1
                return sig

            return _strat

        library[f"S{k:02d}_Trend_{k}"] = _make_base_strat(k)

    library["S22_Shoulder_ICT"] = strategy_shoulder_ict

    def _strat_orb_5m(df: pd.DataFrame) -> pd.Series:
        sig = pd.Series(0, index=df.index, dtype=int)
        if not isinstance(df.index, pd.DatetimeIndex) or df.empty:
            return sig
        unique_days = sorted(set(pd.to_datetime(df.index).date))
        for d in unique_days:
            res = evaluate_orb_5m_signal(df, d, use_1h_sr_filter=True)
            if res is not None:
                sig_ts = pd.Timestamp(res["signal_time"])
                if sig_ts in sig.index:
                    sig.loc[sig_ts] = 1 if res["signal"] == "BUY" else -1
        return sig

    library["S23_ORB_15m_5m_Exec"] = _strat_orb_5m
    return library


class PassListManager:
    """
    Manages daily-once pass list generation, 30-day lock persistence across restarts,
    profitable combinations tracking, and loss audit tracking for PASS strategies.
    """

    def __init__(self, state_dir: Path = STATE_DIR, lock_days: int = 30) -> None:
        self.state_dir = state_dir
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.lock_days = lock_days
        self.pass_file = self.state_dir / "pass_list_30d.json"
        self.profit_file = self.state_dir / "profitable_combinations.json"
        self.loss_audit_file = self.state_dir / "passed_strategy_losses.json"

    def _now_ist(self) -> datetime:
        return datetime.now(IST)

    def is_locked_and_fresh(self) -> bool:
        if not self.pass_file.exists():
            return False
        data = json.loads(self.pass_file.read_text(encoding="utf-8"))
        locked_until_str = data.get("locked_until")
        last_run_str = data.get("last_eod_run")
        if not locked_until_str or not last_run_str:
            return False

        now = self._now_ist()
        locked_until = datetime.fromisoformat(locked_until_str)
        last_run = datetime.fromisoformat(last_run_str)

        same_day = last_run.date() == now.date()
        within_30d = now < locked_until
        return within_30d and same_day

    def has_active_30d_pass_list(self) -> bool:
        if not self.pass_file.exists():
            return False
        data = json.loads(self.pass_file.read_text(encoding="utf-8"))
        locked_until_str = data.get("locked_until")
        if not locked_until_str:
            return False
        return self._now_ist() < datetime.fromisoformat(locked_until_str)

    def load_pass_list(self) -> Optional[Dict[str, object]]:
        if not self.pass_file.exists():
            return None
        return json.loads(self.pass_file.read_text(encoding="utf-8"))

    def save_daily_pass_list(
        self,
        passed_by_tier: Dict[str, List[Dict[str, object]]],
        force_new_30d_cycle: bool = False,
    ) -> Dict[str, object]:
        now = self._now_ist()
        existing = self.load_pass_list()

        if existing and not force_new_30d_cycle and self.has_active_30d_pass_list():
            locked_until = existing["locked_until"]
        else:
            locked_until = (now + timedelta(days=self.lock_days)).isoformat()

        payload: Dict[str, object] = {
            "last_eod_run": now.isoformat(),
            "locked_until": locked_until,
            "tiers": passed_by_tier,
        }
        self.pass_file.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return payload

    def record_profitable_combination(
        self,
        tier: int,
        combo_key: str,
        win_count: int,
        profit_pct: float,
        profit_rs: float,
    ) -> None:
        records: List[Dict[str, object]] = []
        if self.profit_file.exists():
            records = json.loads(self.profit_file.read_text(encoding="utf-8"))

        records.append(
            {
                "timestamp": self._now_ist().isoformat(),
                "tier": tier,
                "combination": combo_key,
                "win_count": win_count,
                "profit_pct": round(profit_pct, 2),
                "profit_rs": round(profit_rs, 2),
            }
        )
        self.profit_file.write_text(json.dumps(records, indent=2), encoding="utf-8")

    def record_passed_strategy_loss(
        self,
        tier: int,
        combo_key: str,
        symbol: str,
        loss_pct: float,
        loss_rs: float,
        reason: str,
    ) -> None:
        records: List[Dict[str, object]] = []
        if self.loss_audit_file.exists():
            records = json.loads(self.loss_audit_file.read_text(encoding="utf-8"))

        records.append(
            {
                "timestamp": self._now_ist().isoformat(),
                "tier": tier,
                "combination": combo_key,
                "symbol": symbol,
                "loss_pct": round(loss_pct, 2),
                "loss_rs": round(loss_rs, 2),
                "reason": reason,
                "review_action": "REVIEW_REMOVE_OR_KEEP",
            }
        )
        self.loss_audit_file.write_text(json.dumps(records, indent=2), encoding="utf-8")


def init_tier_ledgers(tiers: Tuple[int, ...] = (10000, 50000, 100000)) -> Dict[int, TierLedger]:
    return {t: TierLedger(tier=t, cash=float(t)) for t in tiers}
