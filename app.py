from bisect import bisect_left, bisect_right
import datetime as dt
import html as _html
import io
import itertools
import json
import re
import threading
import time as _time
from datetime import datetime, time, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import requests
import streamlit as st
import streamlit.components.v1 as components
import yfinance as yf
from plotly.subplots import make_subplots
from streamlit_autorefresh import st_autorefresh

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

# ----------------------------------------------------------------------------
# Config & Persistence Files
# ----------------------------------------------------------------------------
IST = ZoneInfo("Asia/Kolkata")
STATE_FILE = Path(__file__).with_name("paper_state.json")
MY_FILE = Path(__file__).with_name("my_trades.json")
LINES_FILE = Path(__file__).with_name("my_lines.json")
EOD_CAPITAL_LOG_FILE = Path(__file__).with_name("eod_capital_10k_50k_100k_log.json")
AUTO_PAPER_FILE = Path(__file__).with_name("auto_paper_10k_50k_100k.json")
PASSED_COMBOS_FILE = Path(__file__).with_name("passed_combinations_by_capital.json")
PASS_LOCK_30D_FILE = Path(__file__).with_name("pass_list_30d_lock.json")
PROFITABLE_COMBOS_FILE = Path(__file__).with_name("profitable_strategy_combinations.json")
PASSED_LOSS_LIST_FILE = Path(__file__).with_name("passed_strategy_losses.json")

CAPITAL_TIERS = [10000.0, 50000.0, 100000.0]
PAPER_DAYS = 30
DEFAULT_CAPITAL = 5000
SQUARE_OFF = time(15, 15)
MAIN_URL = "https://archives.nseindia.com/content/equities/EQUITY_L.csv"
SME_URL = "https://archives.nseindia.com/emerge/corporates/content/SME_EQUITY_L.csv"
FALLBACK = ["RELIANCE", "TCS", "HDFCBANK", "INFY", "ICICIBANK", "SBIN", "ITC", "LT",
            "BHARTIARTL", "TATAMOTORS", "ONGC", "NHPC", "IRFC", "YESBANK", "SUZLON"]

LIQUID_BASKET = [
    "RELIANCE.NS", "TCS.NS", "HDFCBANK.NS", "INFY.NS", "ICICIBANK.NS",
    "SBIN.NS", "ITC.NS", "LT.NS", "BHARTIARTL.NS", "AXISBANK.NS",
    "KOTAKBANK.NS", "HINDUNILVR.NS", "BAJFINANCE.NS", "MARUTI.NS",
    "SUNPHARMA.NS", "TATASTEEL.NS", "NTPC.NS", "POWERGRID.NS",
    "ONGC.NS", "COALINDIA.NS", "WIPRO.NS", "HCLTECH.NS",
    "ASIANPAINT.NS", "TITAN.NS", "ULTRACEMCO.NS", "JSWSTEEL.NS",
]

st.set_page_config(page_title="Trading Assistant v3.0 (Merged)", page_icon="📈", layout="wide")

NOTE_BG = {"info": "#1d4ed8", "success": "#15803d", "warning": "#b45309", "error": "#b91c1c", "wait": "#475569"}


def note(kind: str, text: str):
    """Solid-colour alert box with white text: readable in both light and dark themes."""
    t = _html.escape(str(text))
    t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
    t = t.replace("\n\n", "<br><br>").replace("\n", "<br>")
    st.markdown(f'<div class="note" style="background:{NOTE_BG[kind]};color:#ffffff !important;padding:12px 14px;'
                f'border-radius:10px;margin:6px 0;line-height:1.5;font-size:0.97rem">{t}</div>',
                unsafe_allow_html=True)


def show_table(df, fmt=None, max_rows=200):
    """Themed HTML table (readable on any theme, scrolls sideways on mobile)."""
    if df is None or df.empty:
        return
    fm = {k: (lambda v, f=f: f.format(v) if pd.notna(v) else "—") for k, f in (fmt or {}).items() if k in df.columns}
    h = df.head(max_rows).to_html(index=False, classes="tbl", border=0, escape=True, formatters=fm)
    for txt, c in (("BUY WATCH", "g"), ("SELL SETUP", "r"), ("WAIT / NO TRADE", "n"), ("TAKE PROFIT", "o"), ("EXIT", "r"), ("HOLD", "n"),
                   ("✅ BUY", "g"), ("⚠️ BUY (careful)", "o"), ("⏳ WAIT", "o"), ("❌ DO NOT BUY", "r"),
                   ("PASS ✅", "g"), ("FAIL ❌", "r")):
        h = h.replace(f">{txt}<", f'><span class="pill {c}">{txt}</span><')
    h = "".join(line.strip() for line in h.splitlines())
    st.markdown(f'<div class="tblwrap">{h}</div>', unsafe_allow_html=True)


# Optional password
try:
    _pw = st.secrets.get("APP_PASSWORD")
except Exception:
    _pw = None
if _pw and not st.session_state.get("auth"):
    _entered = st.text_input("Password / கடவுச்சொல்", type="password")
    if _entered and _entered == _pw:
        st.session_state["auth"] = True
        st.rerun()
    elif _entered:
        note("error", "Wrong password")
    st.stop()


def now_ist() -> datetime:
    return datetime.now(IST)


# ----------------------------------------------------------------------------
# Session state initialization
# ----------------------------------------------------------------------------
for k, v in {"alerted": set(), "alert_log": [], "speak_queue": [], "scan": None, "do_scan": False}.items():
    if k not in st.session_state:
        st.session_state[k] = v


def new_state(capital: float) -> dict:
    return {"start": now_ist().isoformat(), "capital": float(capital), "cash": float(capital),
            "positions": [], "closed": [], "next_id": 1}


def load_state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text())
    except Exception:
        return new_state(DEFAULT_CAPITAL)


def save_state():
    try:
        STATE_FILE.write_text(json.dumps(st.session_state.paper, indent=1))
    except Exception:
        pass


if "paper" not in st.session_state:
    st.session_state.paper = load_state()
    save_state()


# ----------------------------------------------------------------------------
# Sidebar (Exact appold.py layout & controls)
# ----------------------------------------------------------------------------
THEMES = {
    "Dark": dict(bg="#0b1220", sb="#111a2e", fg="#f8fafc", muted="#cbd5e1", card="#16223b",
                 border="#2b3a5c", accent="#3b82f6", plotly="plotly_dark"),
    "Light": dict(bg="#ffffff", sb="#f1f5f9", fg="#0f172a", muted="#475569", card="#f1f5f9",
                  border="#cbd5e1", accent="#2563eb", plotly="plotly_white"),
}

with st.sidebar:
    st.header("Settings")
    view = st.radio("View", ["Simple", "Advanced"], horizontal=True)
    simple = view == "Simple"
    mode = st.radio("1️⃣ Trading style", ["Intraday (same day)", "Swing (2–5 days)", "Both (Swing + Intraday)"], index=2)
    is_both = mode.startswith("Both")
    if is_both:
        active_scan = st.radio("Scanner view / Auto paper-trade", ["Intraday", "Swing"], horizontal=True)
        is_intraday = active_scan == "Intraday"
        st.caption("Both scanners run in the background. This selector changes the results shown; Automatic mode can paper-buy qualifying setups from BOTH scanners.")
    else:
        is_intraday = mode.startswith("Intraday")
    auto_mode = st.radio("🤖 Buy / sell mode", ["Manual (I press Paper BUY)", "Automatic (app trades paper money)"],
                         index=1).startswith("Automatic")

    st.markdown("**2️⃣ Share price filter**")
    use_price = st.checkbox("Use price filter", value=True)
    pc1, pc2 = st.columns(2)
    p_min = pc1.number_input("Min ₹", 0, 5000, 0, 10, disabled=not use_price)
    p_max = pc2.number_input("Max ₹", 0, 5000, 5000, 10, disabled=not use_price)
    price_lo, price_hi = (p_min, max(p_min, p_max)) if use_price else (0, 10**9)
    pf_text = f"₹{price_lo:,}–₹{price_hi:,}" if use_price else "off"

    query = st.text_input("3️⃣ 🔎 Search stock (name or symbol)", key="query")
    trade_cap = st.number_input("💰 Amount per trade (₹) — whole shares only", 100, 1000000, 1000, 100)

    with st.expander("⚙️ More settings"):
        no_limits = st.checkbox("♾ No limits for now (unlimited buy & sell, no daily-loss stop, no 30-day end)", value=False)
        st.caption("The limit boxes below only work when ♾ is switched off.")
        theme_name = st.radio("Theme", ["Dark", "Light"], horizontal=True)
        alert_lang = st.radio("Alert language / எச்சரிக்கை மொழி", ["Tamil + English", "Tamil", "English"])
        speak = st.checkbox("Speak alerts (browser voice)", value=False)
        boards = st.multiselect("Segment", ["Main Board", "SME"], default=["Main Board", "SME"])
        risk_pct = st.slider("Risk per trade (% of capital)", 0.1, 1.0, 0.5, 0.1)
        st.markdown("**💸 INDmoney / INDstocks charges** (edit if your plan differs)")
        free_delivery = st.checkbox("My plan has FREE delivery brokerage", value=False)
        brk_pct = st.number_input("Brokerage % of order value", 0.0, 1.0, 0.1, 0.01)
        brk_cap = st.number_input("Brokerage cap ₹ per order", 0.0, 100.0, 20.0, 1.0)
        brk_min = st.number_input("Brokerage minimum ₹ per order", 0.0, 20.0, 2.0, 0.5)
        dp_fee = st.number_input("DP charge ₹ when you SELL a delivery stock (before 18% GST)", 0.0, 50.0, 18.5, 0.5)
        stcg_pct = st.number_input("Tax on short-term delivery profit (%) — 20% + 4% cess", 0.0, 50.0, 20.8, 0.1)
        slab_pct = st.number_input("Tax on intraday profit (%) — your income-tax slab", 0.0, 50.0, 20.0, 1.0)
        mkt_filter = st.checkbox("Don't buy when Nifty 50 is in a downtrend", value=True)
        st.markdown("**📐 Opening deviation (intraday)**")
        dev_pct = st.number_input("9:20 close ± this %", 0.05, 2.0, 0.4011, 0.0001, format="%.4f")
        dev_rr = st.selectbox("Opening deviation: reward : risk", [3, 4], index=0)
        loss_limit = st.number_input("Daily loss limit (% of capital)", 0.5, 10.0, 2.0, 0.5)
        max_pos = st.number_input("Max open positions", 1, 10, 5, 1)
        max_trades_day = st.number_input("Max new trades per day", 1, 20, 5, 1)
        swing_days = st.number_input("Swing: max days to hold", 2, 30, 10, 1)
        auto_min_strats = 1
        st.caption("Auto BUY: one strategy's complete rules + shared safety checks are enough.")
        auto_max_open = st.number_input("Automatic: max trades open at once", 1, 10, 3, 1)
        refresh_seconds = st.selectbox("Market-data fetch interval (s)", [30, 60, 120], index=1)
        ui_seconds = st.selectbox("UI refresh (s) — 10 is gentler on mobile data", [1, 2, 5, 10], index=3)
        compact_chart = st.checkbox("Compact charts (mobile)", value=False)
        st.markdown("**Auto picks**")
        auto_scan = st.checkbox("Auto-scan for picks (no button needed)", value=True)
        scan_every = st.selectbox("Auto-scan every (min)", [3, 5, 10, 15], index=1)
        scan_size = st.selectbox("Stocks per auto-scan", [100, 200, 400, 800, 2000], index=2)
        safe_only = st.checkbox("Picks: safe stocks only (Main Board, EQ, liquid)", value=True)
        pick_n = st.selectbox("Stocks to line up (best first)", [5, 10, 20, 30], index=1)
        st.markdown("**🎯 10k / 50k / 100k Multi-Tier Backtest & 30-Day Lock**")
        bt_start_date = st.text_input("2008+ Backtest Start Date", value="2008-01-01", key="bt_start_date")
        win_min, win_max = st.slider("Win Rate Filter (Min % → Max %)", 0.0, 100.0, (45.0, 100.0), 1.0, key="win_rate_slider")
        st.caption("NSE list blocked? Upload EQUITY_L.csv (Main) and/or SME_EQUITY_L.csv.")
        uploads = st.file_uploader("NSE CSV files", type="csv", accept_multiple_files=True)
        st.caption("Yahoo Finance data is free, unofficial and may be delayed.")

compact_chart = compact_chart or simple
if no_limits:
    max_pos = max_trades_day = loss_limit = auto_max_open = 10**6


def calc_charges(side: str, value: float, product: str) -> float:
    if value <= 0:
        return 0.0
    delivery = product == "delivery"
    brokerage = 0.0 if (delivery and free_delivery) else max(min(value * brk_pct / 100, brk_cap), brk_min)
    exch, sebi = value * 0.00297 / 100, value * 0.0001 / 100
    if delivery:
        stt = value * 0.1 / 100
        stamp = value * 0.015 / 100 if side == "BUY" else 0.0
        dp = dp_fee if side == "SELL" else 0.0
    else:
        stt = value * 0.025 / 100 if side == "SELL" else 0.0
        stamp = value * 0.003 / 100 if side == "BUY" else 0.0
        dp = 0.0
    gst = 0.18 * (brokerage + exch + sebi + dp)
    return brokerage + stt + exch + sebi + stamp + dp + gst


def trade_economics(qty: int, buy_px: float, sell_px: float, product: str) -> dict:
    gross = (sell_px - buy_px) * qty
    ch = calc_charges("BUY", buy_px * qty, product) + calc_charges("SELL", sell_px * qty, product)
    net = gross - ch
    tax = max(net, 0.0) * (slab_pct if product == "intraday" else stcg_pct) / 100
    return dict(gross=gross, charges=ch, net=net, tax=tax, after_tax=net - tax)


prod_now = "intraday" if is_intraday else "delivery"
fee_pct = round((calc_charges("BUY", trade_cap, prod_now) + calc_charges("SELL", trade_cap, prod_now)) / (2 * trade_cap) * 100, 4)
flat_sell_fee = 0.0

T = THEMES[theme_name]
CSS = """
.stApp, [data-testid="stAppViewContainer"], [data-testid="stMain"] { background: __BG__ !important; }
[data-testid="stHeader"] { background: __BG__ !important; }
[data-testid="stHeader"] * { color: __FG__ !important; fill: __FG__ !important; }
[data-testid="stSidebar"], [data-testid="stSidebar"] > div { background: __SB__ !important; }
.stApp h1, .stApp h2, .stApp h3, .stApp h4, .stApp p, .stApp li, .stApp label, .stApp span, .stApp summary,
.stApp small, [data-testid="stMarkdownContainer"] *, [data-testid="stWidgetLabel"] *, label * { color: __FG__ !important; }
.stApp h1, .stApp h2, .stApp h3 { font-weight: 700 !important; }
:where(.stApp *:not(.note):not(.note *):not(.pill):not(button):not(button *):not(a)) { color: __FG__ !important; }
:where([data-baseweb="popover"] *:not(button):not(button *)) { color: __FG__ !important; }
[data-baseweb="tooltip"], [data-baseweb="tooltip"] div { background: __CARD__ !important; color: __FG__ !important; }
[data-testid="stToast"], [data-testid="stToast"] > div, div[data-baseweb="toast"], div[data-baseweb="toast"] > div {
  background: #1d4ed8 !important; border-radius: 10px !important; }
[data-testid="stToast"] *, div[data-baseweb="toast"] * { color: #ffffff !important; }
[data-testid="stCaptionContainer"], [data-testid="stCaptionContainer"] * { color: __MUTED__ !important; opacity: 1 !important; }
[data-testid="stMetric"] { background: __CARD__; border: 1px solid __BORDER__; padding: 10px 14px; border-radius: 10px; }
[data-testid="stMetricLabel"] * { color: __MUTED__ !important; }
[data-testid="stMetricValue"] * { color: __FG__ !important; font-weight: 700; }
button[role="tab"] p { color: __FG__ !important; font-weight: 600; }
button[role="tab"][aria-selected="true"] p { color: __ACCENT__ !important; }
[data-testid="stExpander"] { background: __CARD__; border: 1px solid __BORDER__ !important; border-radius: 10px; }
[data-testid="stExpander"] summary * { color: __FG__ !important; font-weight: 600; }
[data-testid="stVerticalBlockBorderWrapper"] { border-color: __BORDER__ !important; }
input, textarea, [data-baseweb="select"] > div, [data-baseweb="input"], [data-baseweb="base-input"] {
  background: __CARD__ !important; color: __FG__ !important; border-color: __BORDER__ !important; }
[data-baseweb="select"] *, input, textarea { color: __FG__ !important; }
[data-baseweb="popover"], [data-baseweb="popover"] ul, [data-baseweb="popover"] li, [data-baseweb="menu"] {
  background: __CARD__ !important; color: __FG__ !important; }
[data-testid="stNumberInput"] button { background: __CARD__ !important; }
[data-testid="stNumberInput"] button * { color: __FG__ !important; fill: __FG__ !important; }
[data-testid="stFileUploaderDropzone"] { background: __CARD__ !important; border: 1px dashed __BORDER__; }
[data-testid="stFileUploader"] button { background: __ACCENT__ !important; }
[data-testid="stFileUploader"] button * { color: #ffffff !important; }
.stButton > button, .stDownloadButton > button { background: __ACCENT__; border: none; border-radius: 8px; font-weight: 600; }
.stButton > button *, .stDownloadButton > button * { color: #ffffff !important; }
.stButton > button:disabled { background: __BORDER__; opacity: 0.6; }
.stApp .note, .stApp .note * { color: #ffffff !important; }
.stApp .plan, .stApp .plan * { color: #ffffff !important; }
.tblwrap { overflow-x: auto; }
.tbl { width: 100%; border-collapse: collapse; font-size: 0.9rem; }
.tbl th { background: __CARD__; text-align: left !important; padding: 8px; border-bottom: 2px solid __BORDER__; white-space: nowrap; }
.tbl td { padding: 7px 8px; border-bottom: 1px solid __BORDER__; white-space: nowrap; }
.tbl th, .tbl td { color: __FG__ !important; }
.tbl td:last-child { white-space: normal; min-width: 220px; }
.stApp .pill { display: inline-block; padding: 2px 9px; border-radius: 999px; font-weight: 700; font-size: 0.8rem; color: #ffffff !important; }
.pill.g { background: #15803d; } .pill.r { background: #b91c1c; } .pill.o { background: #b45309; } .pill.n { background: #475569; }
@media (max-width: 640px) {
  .block-container { padding: 1rem 0.6rem !important; }
  h1 { font-size: 1.5rem !important; }
  [data-testid="stMetricValue"] { font-size: 1.15rem !important; }
}
"""
for _k, _v in (("BG", T["bg"]), ("SB", T["sb"]), ("FG", T["fg"]), ("MUTED", T["muted"]), ("CARD", T["card"]),
               ("BORDER", T["border"]), ("ACCENT", T["accent"])):
    CSS = CSS.replace(f"__{_k}__", _v)
st.markdown(f"<style>{CSS}</style>", unsafe_allow_html=True)

if not st.session_state.do_scan:
    st_autorefresh(interval=ui_seconds * 1000, key="ui_refresh")

st.title("Trading Assistant v3.0 — 23 Strategies + 10k/50k/100k Auto Tiers + OTM/ATM/ITM")
st.caption("Educational paper-trading prototype | 23 Strategies (#21 Base + #22 Shoulder/ICT + #23 15m ORB/5m Exec) | No broker orders | Data may be delayed")
with st.expander("❓ How to use — 4 steps / எப்படி பயன்படுத்துவது", expanded=simple):
    st.markdown("""
**1. Choose (left sidebar — on mobile tap the ❯ arrow at top-left):** Intraday, Swing, or Both scanners → price range → search → pick the stock. In Both mode, choose which scanner to view and auto-paper-trade.
**2. Read the big colour box:**
✅ **BUY** = buy now (🔵 buy price, 🔴 stop-loss, 🟢 target are shown) · ⏳ **WAIT** = good stock, wrong time · ❌ **DO NOT BUY** = skip it.
**3. Practice first:** Automatic mode can paper-buy multiple qualifying setups across **23 strategies**, plus check the **💰 10k / 50k / 100k Tiers & 30d Lock** tab and **🎯 OTM/ATM/ITM Options** tab.
**4. Find ideas:** open the **Find stocks** tab → *Run scanner* → pick a 🟢 BUY WATCH stock.

பச்சை = வாங்கும் கவனிப்பு · சிவப்பு = விற்க/வெளியேறு · ஆரஞ்சு = லாபம் எடு · சாம்பல் = காத்திரு.
""")


# ----------------------------------------------------------------------------
# Alerts (Tamil + English)
# ----------------------------------------------------------------------------
def alert(key: str, en: str, ta: str):
    if key in st.session_state.alerted:
        return
    st.session_state.alerted.add(key)
    msg = {"Tamil + English": f"{ta}\n{en}", "Tamil": ta, "English": en}[alert_lang]
    st.session_state.alert_log.insert(0, (now_ist().strftime("%d %b %H:%M:%S"), msg))
    st.session_state.alert_log = st.session_state.alert_log[:100]
    st.toast(msg, icon="🔔")
    if speak:
        if alert_lang in ("Tamil + English", "Tamil"):
            st.session_state.speak_queue.append((ta, "ta-IN"))
        if alert_lang in ("Tamil + English", "English"):
            st.session_state.speak_queue.append((en, "en-IN"))


# ----------------------------------------------------------------------------
# Universe
# ----------------------------------------------------------------------------
def parse_nse(d: pd.DataFrame, board: str) -> pd.DataFrame:
    d.columns = [c.strip() for c in d.columns]
    sym = d["SYMBOL"].astype(str).str.strip()
    name = d["NAME OF COMPANY"].astype(str).str.strip() if "NAME OF COMPANY" in d else sym
    ser = d["SERIES"].astype(str).str.strip() if "SERIES" in d else "EQ"
    return pd.DataFrame({"Symbol": sym, "Name": name, "Board": board, "Series": ser, "Ticker": sym + ".NS"})


def fetch_csv(url: str) -> pd.DataFrame:
    r = requests.get(url, headers={"User-Agent": "Mozilla/5.0", "Accept": "text/csv,*/*"}, timeout=20)
    r.raise_for_status()
    return pd.read_csv(io.StringIO(r.text))


@st.cache_data(ttl=86400, show_spinner="Loading NSE Main Board + SME lists…")
def load_universe():
    frames, notes = [], []
    for url, board in ((MAIN_URL, "Main Board"), (SME_URL, "SME")):
        try:
            frames.append(parse_nse(fetch_csv(url), board))
        except Exception as e:
            notes.append(f"{board} list unavailable ({type(e).__name__})")
    if not frames:
        fb = pd.DataFrame({"Symbol": FALLBACK, "Name": FALLBACK, "Board": "Main Board"})
        fb["Ticker"] = fb["Symbol"] + ".NS"
        fb["Series"] = "EQ"
        return fb, "Using small built-in fallback list. " + "; ".join(notes)
    return pd.concat(frames, ignore_index=True), "; ".join(notes)


universe, uni_note = load_universe()
extra = []
for f in uploads or []:
    try:
        extra.append(parse_nse(pd.read_csv(f), "SME" if "sme" in f.name.lower() else "Main Board"))
    except Exception as e:
        with st.sidebar:
            note("error", f"{f.name}: {e}")
if extra:
    universe = pd.concat([universe] + extra, ignore_index=True)
universe = universe.drop_duplicates("Ticker").reset_index(drop=True)
if uni_note and not extra:
    with st.sidebar:
        note("warning", uni_note)

uni_board = universe[universe["Board"].isin(boards)]
matches = uni_board
if query:
    q = query.strip().lower()
    matches = uni_board[uni_board["Symbol"].str.lower().str.contains(q, regex=False)
                        | uni_board["Name"].str.lower().str.contains(q, regex=False)]
if query:
    matches = (matches.assign(_x=matches["Symbol"].str.lower() != query.strip().lower())
               .sort_values(["_x", "Symbol"]).drop(columns="_x").head(400))
else:
    matches = matches.sort_values("Symbol").head(400)
if matches.empty:
    note("warning", "No stocks match your search / segment selection.")
    st.stop()
labels = {r.Ticker: f"{r.Symbol} — {r.Name[:35]} [{'SME' if r.Board == 'SME' else 'Main'}]"
          for r in matches.itertuples()}
with st.sidebar:
    ticker = st.selectbox(f"4️⃣ Pick stock ({len(matches):,} matches)", list(labels), format_func=labels.get)

period, interval = ("5d", "5m") if is_intraday else ("6mo", "1d")
chart_period = "5d" if is_intraday else "1y"
bucket = int(_time.time() // refresh_seconds)


# ----------------------------------------------------------------------------
# Data + indicators + 15m ORB / Fakeout Helpers (from app_5.py)
# ----------------------------------------------------------------------------
def flatten(df: pd.DataFrame) -> pd.DataFrame:
    if isinstance(df.columns, pd.MultiIndex):
        df = df.copy()
        df.columns = df.columns.get_level_values(0)
    return df


@st.cache_data(ttl=900, max_entries=300, show_spinner=False)
def get_ohlc(tk: str, per: str, itv: str, bucket_: int) -> pd.DataFrame:
    df = yf.download(tk, period=per, interval=itv, auto_adjust=True, progress=False, threads=False)
    return flatten(df).dropna()


def extract_15m_orb_range_ist(df_intraday: pd.DataFrame, trade_date: dt.date) -> Optional[Tuple[float, float]]:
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


def extract_1h_sr_zone_ist(df_intraday: pd.DataFrame, trade_date: dt.date) -> Optional[Tuple[float, float]]:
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


def add_indicators(df: pd.DataFrame, intraday: bool) -> pd.DataFrame:
    df = df.copy()
    c = df["Close"]
    df["EMA20"] = c.ewm(span=20, adjust=False).mean()
    df["EMA50"] = c.ewm(span=50, adjust=False).mean()
    d = c.diff()
    gain = d.clip(lower=0).rolling(14).mean()
    loss = (-d.clip(upper=0)).rolling(14).mean()
    rsi = 100 - 100 / (1 + gain / loss.replace(0, np.nan))
    df["RSI14"] = rsi.where(loss != 0, 100.0)
    df["VolAvg20"] = df["Volume"].rolling(20).mean()
    tr = pd.concat([df["High"] - df["Low"], (df["High"] - c.shift()).abs(),
                    (df["Low"] - c.shift()).abs()], axis=1).max(axis=1)
    df["ATR14"] = tr.rolling(14).mean()
    ma, sd = c.rolling(20).mean(), c.rolling(20).std()
    df["BB_U"], df["BB_L"] = ma + 2 * sd, ma - 2 * sd
    macd = c.ewm(span=12, adjust=False).mean() - c.ewm(span=26, adjust=False).mean()
    df["MACD"] = macd
    df["MACD_S"] = macd.ewm(span=9, adjust=False).mean()
    df["MACD_H"] = df["MACD"] - df["MACD_S"]
    df["EMA200"] = c.ewm(span=200, adjust=False).mean()
    tp_ = (df["High"] + df["Low"] + c) / 3
    mad = tp_.rolling(20).apply(lambda x: np.abs(x - x.mean()).mean(), raw=True)
    df["CCI20"] = (tp_ - tp_.rolling(20).mean()) / (0.015 * mad.replace(0, np.nan))
    hl2 = ((df["High"] + df["Low"]) / 2).to_numpy()
    atr10 = tr.rolling(10).mean().to_numpy()
    cl_ = c.to_numpy()
    n_ = len(df)
    ub, lb = hl2 + 3 * atr10, hl2 - 3 * atr10
    fub, flb = ub.copy(), lb.copy()
    st_line, st_dir = np.full(n_, np.nan), np.zeros(n_)
    for i in range(n_):
        if not np.isfinite(ub[i]):
            continue
        if i == 0 or not np.isfinite(st_line[i - 1]):
            st_dir[i] = 1.0 if cl_[i] > hl2[i] else -1.0
        else:
            fub[i] = ub[i] if (ub[i] < fub[i - 1] or cl_[i - 1] > fub[i - 1]) else fub[i - 1]
            flb[i] = lb[i] if (lb[i] > flb[i - 1] or cl_[i - 1] < flb[i - 1]) else flb[i - 1]
            if st_dir[i - 1] > 0:
                st_dir[i] = -1.0 if cl_[i] < flb[i] else 1.0
            else:
                st_dir[i] = 1.0 if cl_[i] > fub[i] else -1.0
        st_line[i] = flb[i] if st_dir[i] > 0 else fub[i]
    df["ST"], df["ST_DIR"] = st_line, st_dir
    if intraday:
        day = pd.Series(df.index.date, index=df.index)
        tp = (df["High"] + df["Low"] + df["Close"]) / 3
        df["VWAP"] = (tp * df["Volume"]).groupby(day).cumsum() / df["Volume"].groupby(day).cumsum()
    return df


def evaluate(df: pd.DataFrame) -> dict:
    r = df.iloc[-1]
    price, ema20, ema50 = float(r["Close"]), float(r["EMA20"]), float(r["EMA50"])
    rsi = float(r["RSI14"]) if pd.notna(r["RSI14"]) else 50.0
    va = r["VolAvg20"]
    vol_ok = bool(pd.notna(va) and float(r["Volume"]) > float(va))
    trend_ok = ema20 > ema50
    sig = "BUY WATCH" if trend_ok and price > ema20 and 45 <= rsi <= 68 and vol_ok else "WAIT / NO TRADE"
    vr = float(r["Volume"]) / float(va) if pd.notna(va) and va else np.nan
    atr = float(r["ATR14"]) if pd.notna(r["ATR14"]) else price * 0.01
    mh = float(r["MACD_H"]) if pd.notna(r["MACD_H"]) else 0.0
    if price < ema20 and (mh < 0 or ema20 < ema50):
        ex = "EXIT"
    elif rsi >= 72:
        ex = "TAKE PROFIT"
    else:
        ex = "HOLD"
    return dict(price=price, ema20=ema20, ema50=ema50, rsi=rsi, vol_ok=vol_ok, trend_ok=trend_ok,
                signal=sig, vol_ratio=vr, atr=atr, macd_h=mh, exit_sig=ex)


def market_open() -> bool:
    n = now_ist()
    return n.weekday() < 5 and time(9, 15) <= n.time() <= time(15, 30)


def avg_turnover(df: pd.DataFrame) -> float:
    day = pd.Series(df.index.date, index=df.index)
    return float((df["Close"] * df["Volume"]).groupby(day).sum().mean())


# ----------------------------------------------------------------------------
# Paper trading engine (appold.py)
# ----------------------------------------------------------------------------
def paper_window():
    s = st.session_state.paper
    start = datetime.fromisoformat(s["start"])
    end = start + timedelta(days=PAPER_DAYS)
    day_no = (now_ist() - start).days + 1 if no_limits else min(PAPER_DAYS, (now_ist() - start).days + 1)
    return start, end, day_no, (now_ist() >= end) and not no_limits


def live_price(tk: str):
    try:
        d = get_ohlc(tk, "1d", "1m", bucket)
        return float(d["Close"].iloc[-1]) if not d.empty else None
    except Exception:
        return None


def position_signal(p: dict):
    try:
        intr = p["mode"] == "Intraday"
        dd = add_indicators(get_ohlc(p["ticker"], "5d" if intr else "6mo", "5m" if intr else "1d", bucket), intr)
        return evaluate(dd), dd.index[-1]
    except Exception:
        return None, None


def first_hit(p: dict):
    try:
        entry_dt = datetime.fromisoformat(p["time"]).replace(tzinfo=None)

        def naive(ix):
            ix = pd.DatetimeIndex(ix)
            return ix.tz_convert(IST).tz_localize(None) if ix.tz is not None else ix

        frames, start1 = [], None
        d1 = get_ohlc(p["ticker"], "5d", "1m", bucket)
        if d1 is not None and not d1.empty:
            d1 = d1.copy()
            d1.index = naive(d1.index)
            start1 = d1.index[0]
            frames.append(d1[d1.index >= entry_dt])
        if p.get("mode") != "Intraday":
            dd = get_ohlc(p["ticker"], "6mo", "1d", bucket)
            if dd is not None and not dd.empty:
                dd = dd.copy()
                dd.index = naive(dd.index)
                m = dd.index.normalize() > pd.Timestamp(entry_dt.date())
                if start1 is not None:
                    m = m & (dd.index.normalize() < start1.normalize())
                frames.insert(0, dd[m])
        frames = [x for x in frames if len(x)]
        if not frames:
            return None
        f = pd.concat(frames).sort_index()
        stop0, stop1 = p.get("stop0", p["stop"]), p["stop"]
        if p.get("be_time"):
            be = datetime.fromisoformat(p["be_time"]).replace(tzinfo=None)
            stop_arr = np.where(f.index >= be, stop1, stop0)
        else:
            stop_arr = np.full(len(f), stop1, dtype=float)
        o, h, l = f["Open"].to_numpy(float), f["High"].to_numpy(float), f["Low"].to_numpy(float)
        tgt = float(p["target"])
        si, ti = np.where((o <= stop_arr) | (l <= stop_arr))[0], np.where(h >= tgt)[0]
        si, ti = (si[0] if len(si) else None), (ti[0] if len(ti) else None)
        if si is None and ti is None:
            return None
        if ti is None or (si is not None and si <= ti):
            return ("stop", float(o[si]) if o[si] <= stop_arr[si] else float(stop_arr[si]))
        return ("target", float(o[ti]) if o[ti] >= tgt else tgt)
    except Exception:
        return None


def smart_exit(p: dict, e: dict, n, entry_dt):
    days = (n - entry_dt).days
    if days < 1 or not e:
        return None
    c = e["price"]
    if c < e["ema50"]:
        return "Trend break (price fell below EMA 50)"
    if e["ema20"] < e["ema50"] and c < e["ema20"]:
        return "Trend lost (EMA 20 fell below EMA 50)"
    if days >= 4 and c < p["entry"] * 0.995 and e["rsi"] < 45:
        return f"No recovery confirmed after {days} days"
    return None


def hold_text(p: dict, e) -> str:
    if not e or p.get("mode") != "Swing":
        return ""
    why = smart_exit(p, e, now_ist(), datetime.fromisoformat(p["time"]))
    if why:
        return f"🔴 exit: {why}"
    return "🟢 hold: normal dip — trend still up, the stop protects you" if e["price"] < p["entry"] else "🟢 hold"


def today_pnl() -> float:
    t = now_ist().date().isoformat()
    return float(sum(c["pnl"] for c in st.session_state.paper["closed"] if c["exit_time"][:10] == t))


def trade_review_thanglish(trade: dict) -> tuple[str, str]:
    pnl = float(trade.get("pnl", 0) or 0)
    strategy = trade.get("strategy") or "Strategy name save aagala (old trade)"
    reason = str(trade.get("reason", "Manual close"))
    entry = float(trade.get("entry", 0) or 0)
    exit_px = float(trade.get("exit", 0) or 0)
    qty = int(trade.get("qty", 0) or 0)
    fees = float(trade.get("charges", trade.get("entry_fee", 0)) or 0)
    gross = (exit_px - entry) * qty
    if pnl > 0:
        if "Target" in reason:
            return (f"{strategy} → PROFIT. Target reach aagi trade close aachu. Net profit ₹{pnl:,.2f}.",
                    "Next time: same setup conditions, entry reason, SL discipline maintain pannunga; profit vandhadhunaala risk increase panna vendam.")
        return (f"{strategy} → PROFIT. {reason} moolama close aachu. Net profit ₹{pnl:,.2f}.",
                "Next time: entry setup valid-aa irundhucha, exit early-aa pannomaa nu chart-oda compare pannunga.")
    if pnl < 0:
        if gross > 0:
            return (f"{strategy} → NET LOSS. Price movement gross-aa +₹{gross:,.2f}; charges ₹{fees:,.2f} nala final P&L ₹{pnl:,.2f} aachu.",
                    "Next time: small target trades avoid pannitu, brokerage + taxes cover aagura minimum target/R:R irukka nu entry-ku munnaadi check pannunga.")
        if "Stop-loss" in reason:
            return (f"{strategy} → LOSS. Stop-loss hit aagi ₹{pnl:,.2f} loss. Price entry-ku opposite direction-la move aagi SL touch pannirukku.",
                    "Possible reasons: breakout/retest confirm aagala, entry late aagirukkalam, support/resistance fail aagirukkalam, illa market volatility adhigam. Next time: candle close confirmation + volume + trend check pannitu entry; SL-ai random-aa widen panna koodathu.")
        if "Trend break" in reason or "Trend lost" in reason or "recovery" in reason.lower():
            return (f"{strategy} → LOSS. {reason}. Net loss ₹{pnl:,.2f}.",
                    "Next time: EMA20/EMA50 trend alignment, swing structure (HH-HL), and recovery confirmation check pannunga. Signal weak aana trade skip pannalaam.")
        return (f"{strategy} → LOSS. Close reason: {reason}. Net loss ₹{pnl:,.2f}.",
                "Exact cause confirm panna entry/exit chart review venum. Next time: entry reason, candle confirmation, trend, volume, SL distance, and risk:reward note pannunga.")
    return (f"{strategy} → BREAK-EVEN. Net P&L ₹{pnl:,.2f}.",
            "Next time: charges include pannina apram trade genuinely profitable-aa nu check pannunga.")


def close_position(p: dict, price: float, reason: str):
    s = st.session_state.paper
    value = price * p["qty"]
    exit_fee = calc_charges("SELL", value, "intraday" if p["mode"] == "Intraday" else "delivery")
    s["cash"] += value - exit_fee
    pnl = (price - p["entry"]) * p["qty"] - p["entry_fee"] - exit_fee
    s["positions"] = [x for x in s["positions"] if x["id"] != p["id"]]
    closed_trade = {**p, "exit": round(price, 2), "exit_time": now_ist().isoformat(timespec="seconds"),
                    "pnl": round(pnl, 2), "reason": reason,
                    "charges": round(p["entry_fee"] + exit_fee, 2)}
    closed_trade["review_thanglish"], closed_trade["next_time_tip"] = trade_review_thanglish(closed_trade)
    s["closed"].append(closed_trade)
    if pnl < 0:
        record_passed_strategy_loss_entry(
            tier_label="Main Paper Wallet",
            strategy_name=str(p.get("strategy", "Unknown")),
            ticker=str(p.get("ticker", "Unknown")),
            loss_rs=abs(pnl),
            loss_pct=(abs(pnl) / max(float(p["entry"]) * int(p["qty"]), 1.0)) * 100.0,
            reason=reason,
        )
    save_state()


def open_position(tk: str, sym: str, price: float, qty: int, stop: float, target: float,
                  strategy: str = "", why: str = "", auto: bool = False, trade_mode: str | None = None,
                  rule_checks=None, strategy_matches: int = 1, strategy_rule_sets=None):
    s = st.session_state.paper
    chosen_mode = trade_mode or ("Intraday" if is_intraday else "Swing")
    intraday_plan = chosen_mode == "Intraday"
    if not valid_long_plan(float(price), float(stop), float(target), intraday_plan):
        raise ValueError(f"Invalid {chosen_mode} BUY plan: SL/target distance or minimum 1:2 risk:reward check failed.")
    product = "intraday" if intraday_plan else "delivery"
    cost = price * qty
    fee = calc_charges("BUY", cost, product)
    s["cash"] -= cost + fee
    s["positions"].append({"id": s["next_id"], "ticker": tk, "symbol": sym,
                           "mode": chosen_mode, "qty": qty,
                           "entry": round(price, 2), "stop": round(stop, 2), "target": round(target, 2),
                           "entry_fee": fee, "strategy": strategy, "why": why,
                           "strategy_rules": [{"rule": str(lab), "passed": bool(ok)} for lab, ok in (rule_checks or [])],
                           "strategy_matches": int(strategy_matches),
                           "strategy_rule_sets": strategy_rule_sets or [],
                           "stop0": round(stop, 2), "auto": auto,
                           "time": now_ist().isoformat(timespec="seconds")})
    s["next_id"] += 1
    save_state()
    if auto:
        alert(f"entry_{s['next_id']}", f"AUTO BUY: {sym} x{qty} @ ₹{price:,.2f} · stop ₹{stop:,.2f} · target ₹{target:,.2f}",
              f"தானியங்கி வாங்கல்: {sym} x{qty} @ ₹{price:,.2f} · ஸ்டாப் ₹{stop:,.2f} · இலக்கு ₹{target:,.2f}")
    else:
        alert(f"entry_{s['next_id']}", f"Paper BUY: {sym} x{qty} @ ₹{price:,.2f}",
              f"பேப்பர் வாங்கல்: {sym} x{qty} @ ₹{price:,.2f}")


def manage_positions():
    s = st.session_state.paper
    n = now_ist()
    _, _, _, expired = paper_window()
    for p in list(s["positions"]):
        px = live_price(p["ticker"])
        if px is None:
            continue
        sym, entry_dt = p["symbol"], datetime.fromisoformat(p["time"])
        k = f"exit_{p['id']}"
        hit = first_hit(p)
        if hit:
            if hit[0] == "stop":
                close_position(p, hit[1], "Stop-loss")
                alert(k, f"Stop-loss hit: {sym} — sold at ₹{hit[1]:,.2f} (the price touched your stop).",
                      f"ஸ்டாப்-லாஸ் தொட்டது: {sym} — ₹{hit[1]:,.2f} இல் விற்கப்பட்டது.")
            else:
                close_position(p, hit[1], "Target")
                alert(k, f"Target reached: {sym} — sold at ₹{hit[1]:,.2f}.", f"இலக்கை அடைந்தது: {sym} — ₹{hit[1]:,.2f} இல் விற்கப்பட்டது.")
            continue
        sd0 = p["entry"] - p.get("stop0", p["stop"])
        if auto_mode and sd0 > 0 and px >= p["entry"] + sd0 and p["stop"] < p["entry"]:
            p["stop"] = p["entry"]
            p["be_time"] = now_ist().isoformat(timespec="seconds")
            save_state()
            alert(f"be_{p['id']}", f"Profit locked: {sym} reached +1R, stop moved to your buy price ₹{p['entry']:,.2f}.",
                  f"லாபம் பாதுகாப்பு: {sym} +1R அடைந்தது; ஸ்டாப் வாங்கிய விலைக்கு மாற்றப்பட்டது.")
        if px <= p["stop"]:
            close_position(p, px, "Stop-loss")
            alert(k, f"Stop-loss hit: {sym} at ₹{px:,.2f}. Paper position closed.",
                  f"ஸ்டாப்-லாஸ் தொட்டது: {sym} ₹{px:,.2f}. பேப்பர் நிலை மூடப்பட்டது.")
        elif px >= p["target"]:
            close_position(p, px, "Target")
            alert(k, f"Target reached: {sym} at ₹{px:,.2f}. Paper position closed.",
                  f"இலக்கை அடைந்தது: {sym} ₹{px:,.2f}. பேப்பர் நிலை மூடப்பட்டது.")
        elif p["mode"] == "Intraday" and (n.time() >= SQUARE_OFF or n.date() > entry_dt.date()):
            close_position(p, px, "Intraday square-off")
            alert(k, f"Intraday square-off: {sym} closed at ₹{px:,.2f}.",
                  f"இன்ட்ராடே முடிவு: {sym} ₹{px:,.2f} இல் மூடப்பட்டது.")
        elif p["mode"] == "Swing" and (n - entry_dt).days >= swing_days:
            close_position(p, px, f"Swing time-exit ({swing_days} days)")
            alert(k, f"Swing holding limit ({swing_days} days) reached: {sym} closed.",
                  f"ஸ்விங் கால வரம்பு ({swing_days} நாட்கள்) முடிந்தது: {sym} மூடப்பட்டது.")
        elif expired:
            close_position(p, px, "30-day window ended")
            alert(k, f"30-day window ended: {sym} closed.", f"30 நாள் காலம் முடிந்தது: {sym} மூடப்பட்டது.")
        else:
            e, last_bar = position_signal(p)
            why_exit = smart_exit(p, e, n, entry_dt) if (auto_mode and p["mode"] == "Swing" and e) else None
            if why_exit:
                close_position(p, px, why_exit)
                alert(k, f"Exit: {sym} — {why_exit}. Sold at ₹{px:,.2f}.",
                      f"வெளியேற்றம்: {sym} — {why_exit}. ₹{px:,.2f} இல் விற்கப்பட்டது.")
            elif e and e["exit_sig"] == "EXIT":
                alert(f"hold_{p['id']}_EXIT_{last_bar}", f"EXIT signal: {sym} — trend weakening. Consider selling.",
                      f"வெளியேறு சிக்னல்: {sym} — டிரெண்ட் பலவீனம். விற்பனை பரிசீலிக்கவும்.")
            elif e and e["exit_sig"] == "TAKE PROFIT":
                alert(f"hold_{p['id']}_TP_{last_bar}", f"Take-profit zone: {sym} — RSI high; book profit or tighten stop.",
                      f"லாபம் எடுக்கும் நிலை: {sym} — RSI அதிகம்; லாபம் பதிவு செய்யவும் / ஸ்டாப்பை இறுக்கவும்.")
    if expired:
        alert("paper_done", "30-day paper trading is complete. Review your results.",
              "30 நாள் பேப்பர் டிரேடிங் முடிந்தது. முடிவுகளைப் பாருங்கள்.")


manage_positions()


def load_mine() -> dict:
    try:
        return json.loads(MY_FILE.read_text())
    except Exception:
        return {"open": [], "closed": [], "next_id": 1}


def save_mine():
    try:
        MY_FILE.write_text(json.dumps(st.session_state.mine, indent=1))
    except Exception:
        pass


if "mine" not in st.session_state:
    st.session_state.mine = load_mine()


def trades_today() -> int:
    t = now_ist().date().isoformat()
    pst = st.session_state.paper
    return sum(1 for x in pst["positions"] + pst["closed"] if x["time"][:10] == t)


def my_eval(h: dict, px: float, e=None):
    sd = max(h["entry"] - h["stop"], 0.01)
    peak = max(h.get("peak", h["entry"]), px)
    trail = h["stop"]
    if peak >= h["entry"] + sd:
        trail = max(h["stop"], h["entry"], peak - sd)
    if px <= trail:
        state = "STOP"
    elif px >= h["target"]:
        state = "TARGET"
    elif e and e["exit_sig"] == "EXIT":
        state = "WEAK"
    elif px <= h["entry"] - 0.5 * sd:
        state = "FALLING"
    else:
        state = "HOLD"
    return state, trail, peak, sd


def check_my_trades():
    m = st.session_state.mine
    changed = False
    banners = []
    for h in m["open"]:
        px = live_price(h["ticker"])
        if px is None:
            continue
        e, _ = position_signal(h)
        state, trail, peak, sd = my_eval(h, px, e)
        hit = first_hit(h)
        if hit:
            state = "STOP" if hit[0] == "stop" else "TARGET"
            px = hit[1]
            if state == "STOP":
                trail = hit[1]
        if state == "STOP":
            banners.append(f"🔴 **EXIT NOW — {h['symbol']}:** the price touched your stop-loss (₹{trail:,.2f}). Sell it in your "
                           f"INDmoney app now and press “I sold it” in My real trades.  \n"
                           f"உடனே விற்கவும்: {h['symbol']} ஸ்டாப்-லாஸ் தொட்டது.")
        if peak > h.get("peak", 0):
            h["peak"], changed = round(peak, 2), True
        sym_, pct = h["symbol"], (px / h["entry"] - 1) * 100
        if state == "STOP":
            alert(f"my_{h['id']}_stop_{round(trail, 2)}",
                  f"STOP HIT: {sym_} ₹{px:,.2f} is at/below your stop ₹{trail:,.2f}. Exit now in your broker app.",
                  f"ஸ்டாப் தொட்டது: {sym_} ₹{px:,.2f}. உடனே உங்கள் ப்ரோக்கர் ஆப்பில் விற்கவும்.")
        elif state == "TARGET":
            alert(f"my_{h['id']}_target", f"Target reached: {sym_} ₹{px:,.2f}. Book profit or trail the stop.",
                  f"இலக்கை அடைந்தது: {sym_} ₹{px:,.2f}. லாபம் எடுக்கவும்.")
        elif state == "WEAK":
            alert(f"my_{h['id']}_weak_{now_ist().date()}", f"Trend weak: {sym_}. Consider exiting or tightening the stop.",
                  f"டிரெண்ட் பலவீனம்: {sym_}. வெளியேறலாம் அல்லது ஸ்டாப்பை இறுக்கவும்.")
        elif state == "FALLING":
            alert(f"my_{h['id']}_fall_{now_ist().date()}",
                  f"Caution: {sym_} is {abs(pct):.2f}% below your buy price ₹{h['entry']:,.2f}. Stop is ₹{trail:,.2f}.",
                  f"எச்சரிக்கை: {sym_} உங்கள் வாங்கிய விலையை விட {abs(pct):.2f}% குறைவு. ஸ்டாப் ₹{trail:,.2f}.")
    if changed:
        save_mine()
    return banners


real_banners = check_my_trades()


# ----------------------------------------------------------------------------
# Chart (appold.py)
# ----------------------------------------------------------------------------
def build_chart(df: pd.DataFrame, show: list, levels=None, overlays=None, lines=None, height=None) -> go.Figure:
    panels = ["price"] + [p for p in ("Volume", "RSI", "MACD", "CCI") if p in show]
    hs = {"price": 0.55, "Volume": 0.12, "RSI": 0.16, "MACD": 0.17, "CCI": 0.15}
    tot = sum(hs[p] for p in panels)
    fig = make_subplots(rows=len(panels), cols=1, shared_xaxes=True, vertical_spacing=0.02,
                        row_heights=[hs[p] / tot for p in panels])
    fig.add_trace(go.Candlestick(x=df.index, open=df["Open"], high=df["High"], low=df["Low"], close=df["Close"],
                                 name="Price", increasing_line_color="#16a34a", decreasing_line_color="#dc2626"),
                  row=1, col=1)
    for label, col, colr in (("EMA 20", "EMA20", "#2563eb"), ("EMA 50", "EMA50", "#f97316"), ("EMA 200", "EMA200", "#a855f7")):
        if label in show:
            fig.add_trace(go.Scatter(x=df.index, y=df[col], name=label, line=dict(width=2.4, color=colr)), row=1, col=1)
    if "Bollinger" in show:
        for col in ("BB_U", "BB_L"):
            fig.add_trace(go.Scatter(x=df.index, y=df[col], name=col.replace("_", " "),
                                     line=dict(width=1, dash="dot"), opacity=0.6), row=1, col=1)
    if "VWAP" in show and "VWAP" in df:
        fig.add_trace(go.Scatter(x=df.index, y=df["VWAP"], name="VWAP", line=dict(width=1.6, dash="dash")), row=1, col=1)
    if "Supertrend" in show and "ST" in df:
        fig.add_trace(go.Scatter(x=df.index, y=df["ST"], name="Supertrend", line=dict(width=2, color="#14b8a6")), row=1, col=1)
    ov = overlays or {}
    plan = ov.get("plan")
    if plan:
        x_start = df.index[max(0, len(df) - 35)]
        x_end = df.index[-1] if is_intraday else df.index[-1] + pd.offsets.BDay(10)
        if not is_intraday:
            fig.add_trace(go.Scatter(x=[x_end], y=[plan["entry"]], mode="markers", marker=dict(opacity=0), showlegend=False,
                                     hoverinfo="skip"), row=1, col=1)
        for y0, y1, colr in ((plan["stop"], plan["entry"], "#dc2626"), (plan["entry"], plan["target"], "#16a34a")):
            fig.add_shape(type="rect", x0=x_start, x1=x_end, y0=y0, y1=y1, fillcolor=colr, opacity=0.14, line_width=0,
                          layer="below", row=1, col=1)
        for name, y, colr in (("TARGET", plan["target"], "#16a34a"), ("BUY", plan["entry"], "#2563eb"),
                              ("STOP-LOSS", plan["stop"], "#dc2626")):
            fig.add_shape(type="line", x0=x_start, x1=x_end, y0=y, y1=y, line=dict(color=colr, width=2), row=1, col=1)
            fig.add_annotation(x=x_end, y=y, text=f"{name} ₹{y:,.2f}", showarrow=False, xanchor="right", yanchor="bottom",
                               bgcolor=colr, font=dict(color="#ffffff", size=12), row=1, col=1)
    for y0, y1, colr, txt in ov.get("zones", []):
        fig.add_hrect(y0=y0, y1=y1, fillcolor=colr, opacity=0.2, line_width=0, row=1, col=1)
        fig.add_hline(y=(y0 + y1) / 2, line_color=colr, line_width=1.6, line_dash="dot", row=1, col=1,
                      annotation_text=txt, annotation_position="top left", annotation_font=dict(size=12, color=colr))
    for y, colr, txt, dash in ov.get("hlines", []):
        fig.add_hline(y=y, line_color=colr, line_width=2, line_dash=dash, row=1, col=1,
                      annotation_text=txt, annotation_position="top left", annotation_font=dict(size=12, color=colr))
    for name, ser, colr in ov.get("lines", []):
        fig.add_trace(go.Scatter(x=ser.index, y=ser.values, name=name, line=dict(width=2, color=colr, dash="dash")),
                      row=1, col=1)
    for m in ov.get("markers", []):
        fig.add_trace(go.Scatter(x=[m["x"]], y=[m["y"]], mode="markers+text", showlegend=False,
                                 marker=dict(symbol=m["symbol"], size=m.get("size", 13), color=m["color"],
                                             line=dict(width=1, color="#ffffff")),
                                 text=[m["text"]], textposition=m.get("pos", "bottom center"),
                                 textfont=dict(size=11, color=m["color"]), hovertext=m.get("hover", ""),
                                 hoverinfo="text"), row=1, col=1)
    for nt in ov.get("notes", []):
        fig.add_annotation(x=nt["x"], y=nt["y"], text=nt["text"], showarrow=True, arrowhead=2, arrowwidth=2,
                           arrowcolor=nt["color"], ax=-20, ay=nt.get("ay", 55), bgcolor=nt["color"], bordercolor=nt["color"],
                           font=dict(color="#ffffff", size=12), row=1, col=1)
    if levels:
        for name, y, col in levels:
            fig.add_hline(y=y, line_dash="dash", line_color=col, line_width=2, row=1, col=1,
                          annotation_text=f"{name} ₹{y:,.2f}", annotation_position="top right",
                          annotation_font=dict(size=12, color=col))
    for ln in (lines or []):
        lab = ln.get("label") or "My line"
        if ln["kind"] == "h":
            fig.add_hline(y=ln["price"], line_color=ln["color"], line_width=2.4, row=1, col=1,
                          annotation_text=f"{lab} ₹{ln['price']:,.2f}", annotation_position="bottom left",
                          annotation_font=dict(size=12, color=ln["color"]))
        else:
            x0, x1, y0, y1 = pd.Timestamp(ln["x0"]), pd.Timestamp(ln["x1"]), ln["y0"], ln["y1"]
            dt_sec = (x1 - x0).total_seconds()
            if ln.get("extend") and df.index[-1] > x1 and dt_sec > 0:
                y1 = y1 + (y1 - y0) / dt_sec * (df.index[-1] - x1).total_seconds()
                x1 = df.index[-1]
            fig.add_shape(type="line", x0=x0, y0=y0, x1=x1, y1=y1, line=dict(color=ln["color"], width=2.6), row=1, col=1)
            fig.add_annotation(x=x1, y=y1, text=lab, showarrow=False, xanchor="right", yanchor="bottom",
                               font=dict(color=ln["color"], size=12), row=1, col=1)
    for i, p in enumerate(panels[1:], start=2):
        if p == "Volume":
            fig.add_trace(go.Bar(x=df.index, y=df["Volume"], name="Volume"), row=i, col=1)
            fig.add_trace(go.Scatter(x=df.index, y=df["VolAvg20"], name="Vol avg 20", line=dict(width=1)), row=i, col=1)
        elif p == "RSI":
            fig.add_trace(go.Scatter(x=df.index, y=df["RSI14"], name="RSI 14", line=dict(width=1.4)), row=i, col=1)
            for y in (30, 40, 70):
                fig.add_hline(y=y, line_dash="dot", opacity=0.5, row=i, col=1)
        elif p == "MACD":
            fig.add_trace(go.Bar(x=df.index, y=df["MACD_H"], name="MACD hist"), row=i, col=1)
            fig.add_trace(go.Scatter(x=df.index, y=df["MACD"], name="MACD", line=dict(width=1)), row=i, col=1)
            fig.add_trace(go.Scatter(x=df.index, y=df["MACD_S"], name="Signal", line=dict(width=1)), row=i, col=1)
        elif p == "CCI":
            fig.add_trace(go.Scatter(x=df.index, y=df["CCI20"], name="CCI 20", line=dict(width=1.4)), row=i, col=1)
            for y in (-100, 0, 100):
                fig.add_hline(y=y, line_dash="dot", opacity=0.5, row=i, col=1)
    breaks = [dict(bounds=["sat", "mon"])]
    if len(df) > 2 and (df.index[1] - df.index[0]) < pd.Timedelta(hours=20):
        breaks.append(dict(bounds=[15.5, 9.25], pattern="hour"))
    fig.update_xaxes(rangeslider_visible=False, rangebreaks=breaks)
    fig.update_layout(height=height or ((340 + 110 * len(panels)) if compact_chart else 420 + 170 * len(panels)),
                      template=T["plotly"], paper_bgcolor=T["bg"], plot_bgcolor=T["card"], font=dict(color=T["fg"]),
                      margin=dict(l=10, r=10, t=25, b=10), legend=dict(orientation="h", y=1.04))
    return fig


# ----------------------------------------------------------------------------
# 23 Strategies Framework (21 Base + #22 Shoulder/ICT + #23 15m ORB/5m Exec)
# ----------------------------------------------------------------------------
STRAT_NAMES = [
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
DEV_K = 14
DIRECT_KS = (11, 12, 14, 15, 21, 22)
STRAT_ALL = STRAT_NAMES + ["Quick screen rule (scanner)"]


def extract(raw: pd.DataFrame, tk: str):
    if isinstance(raw.columns, pd.MultiIndex):
        lv0 = raw.columns.get_level_values(0)
        if tk in lv0:
            return raw[tk]
        return flatten(raw) if raw.columns.nlevels == 2 and "Close" in lv0 else None
    return raw


def valid_long_plan(entry: float, stop: float, target: float, intraday: bool = False) -> bool:
    vals = np.asarray([entry, stop, target], dtype=float)
    if not np.isfinite(vals).all() or entry <= 0 or stop <= 0 or target <= entry or stop >= entry:
        return False
    risk_pct = (entry - stop) / entry * 100.0
    rr = (target - entry) / (entry - stop)
    reward_pct = (target - entry) / entry * 100.0
    min_risk_pct = 0.20 if intraday else 0.50
    max_risk_pct = 2.50 if intraday else 8.0
    min_reward_pct = 0.60 if intraday else 1.20
    return bool(min_risk_pct <= risk_pct <= max_risk_pct
                and reward_pct >= min_reward_pct
                and rr >= 2.0 - 1e-9)


def pack_strategy_rule_sets(hits, t: int):
    packed = []
    for k, strategy in hits:
        checks = [{"rule": str(label), "passed": bool(values[t]),
                   "kind": ("shared_safety" if "Stop-loss" in label or "Reward : Risk" in label else "strategy_core")}
                  for label, values in strategy["conds"]]
        packed.append({"strategy": STRAT_NAMES[k], "checks": checks})
    return packed


def pack_last_rule_sets(strategy_results):
    packed = []
    for k, result in enumerate(strategy_results):
        if not result.get("signal"):
            continue
        checks = [{"rule": str(label), "passed": bool(passed),
                   "kind": ("shared_safety" if "Stop-loss" in label or "Reward : Risk" in label else "strategy_core")}
                  for label, passed in result.get("checks", [])]
        packed.append({"strategy": STRAT_NAMES[k], "checks": checks})
    return packed


def cluster_levels(vals, tol):
    if not vals:
        return []
    vals = sorted(vals)
    groups = [[vals[0]]]
    for x in vals[1:]:
        if x - float(np.mean(groups[-1])) <= tol:
            groups[-1].append(x)
        else:
            groups.append([x])
    return [(float(np.mean(g)), len(g)) for g in groups]


def sr_arrays(d, w=5, lookback=150):
    h, l, c, at, e50 = (d[k].to_numpy(float) for k in ("High", "Low", "Close", "ATR14", "EMA50"))
    n = len(d)
    ph = [i for i in range(w, n - w) if h[i] >= h[i - w:i + w + 1].max()]
    pl = [i for i in range(w, n - w) if l[i] <= l[i - w:i + w + 1].min()]
    res_near, sup_lvl = np.full(n, np.nan), np.full(n, np.nan)
    sup_cnt, sup_kind = np.zeros(n), np.zeros(n)
    low3 = pd.Series(l).rolling(3, min_periods=1).min().to_numpy()
    for t in range(2 * w, n):
        tol = 0.6 * at[t] if np.isfinite(at[t]) else c[t] * 0.01
        pool = ([h[i] for i in ph[bisect_left(ph, t - lookback):bisect_right(ph, t - w)]]
                + [l[i] for i in pl[bisect_left(pl, t - lookback):bisect_right(pl, t - w)]])
        groups = cluster_levels(pool, tol)
        above = [g[0] for g in groups if g[0] > c[t] * 1.003]
        if above:
            res_near[t] = min(above)
        best = None
        for lv, cnt in groups:
            if lv < c[t] and low3[t] <= lv + tol and low3[t] >= lv - 1.5 * tol and (best is None or lv > best[0]):
                best = (lv, cnt)
        if best:
            sup_lvl[t], sup_cnt[t], sup_kind[t] = best[0], best[1], 1
        elif np.isfinite(e50[t]) and c[t] > e50[t] and e50[t] - 1.5 * tol <= low3[t] <= e50[t] + tol:
            sup_lvl[t], sup_cnt[t], sup_kind[t] = e50[t], 0, 2
    return dict(res_near=res_near, sup_lvl=sup_lvl, sup_cnt=sup_cnt, sup_kind=sup_kind, low3=low3)


def retest_arrays(d, lookback=20, window=10):
    h, l, c, v, va, at = (d[k].to_numpy(float) for k in ("High", "Low", "Close", "Volume", "VolAvg20", "ATR14"))
    n = len(d)
    lvl, retest, brk = np.full(n, np.nan), np.zeros(n, bool), np.full(n, -1)
    active = None
    for t in range(lookback + 1, n):
        tol = 0.6 * at[t] if np.isfinite(at[t]) else c[t] * 0.01
        if active is not None and (t - active[0] > window or c[t] < active[1] - tol):
            active = None
        if active is None:
            r_ = h[t - lookback:t].max()
            if c[t] > r_ and np.isfinite(va[t]) and v[t] > va[t]:
                active = (t, r_)
            continue
        if t > active[0]:
            lvl[t], brk[t] = active[1], active[0]
            retest[t] = bool(l[t] <= active[1] + tol and c[t] > active[1])
    return dict(rt_lvl=lvl, rt_retest=retest, rt_brk=brk)


def smc_arrays(d, w=2):
    o, h, l, c, at = (d[x].to_numpy(float) for x in ("Open", "High", "Low", "Close", "ATR14"))
    n = len(d)
    is_ph, is_pl = np.zeros(n, bool), np.zeros(n, bool)
    for i in range(w, n - w):
        if h[i] >= h[i - w:i + w + 1].max() and h[i] > h[i - 1]:
            is_ph[i] = True
        if l[i] <= l[i - w:i + w + 1].min() and l[i] < l[i - 1]:
            is_pl[i] = True
    nanf = lambda: np.full(n, np.nan)
    brk_kind, struct = np.zeros(n), np.zeros(n)
    ub_age, ub_lvl, ub_kind = np.full(n, 999.0), nanf(), np.zeros(n)
    leg_H, leg_L = nanf(), nanf()
    fvg_in, poi_in, poi_any, sn_entry = (np.zeros(n, bool) for _ in range(4))
    fvg_top, fvg_bot, poi_top, poi_bot, poi_ztop, poi_zbot = (nanf() for _ in range(6))
    sn_prog, sn_s, sn_b, sn_cnt = np.zeros(n), np.full(n, -1.0), np.full(n, -1.0), np.zeros(n)
    sn_lvl, sn_ftop, sn_fbot, sn_low = nanf(), nanf(), nanf(), nanf()
    last_sh = last_sl = np.nan
    trend, up_idx, up_lvl, up_kind = 0, -1, np.nan, 0
    leg, pl_piv, fvgs, obs, setup = None, [], [], [], None
    for t in range(n):
        tol = 0.3 * at[t] if np.isfinite(at[t]) else c[t] * 0.003
        p = t - w
        if p >= w:
            if is_ph[p]:
                last_sh = h[p]
                lo_ = l[max(0, p - 40):p + 1].min()
                if np.isfinite(at[p]) and h[p] - lo_ >= 2 * at[p]:
                    leg = (lo_, h[p])
            if is_pl[p]:
                last_sl = l[p]
                pl_piv.append((p, l[p]))
        broke_up = False
        if np.isfinite(last_sh) and c[t] > last_sh:
            kind = 1 if trend >= 0 else 2
            brk_kind[t], up_idx, up_lvl, up_kind = kind, t, last_sh, kind
            trend, last_sh, broke_up = 1, np.nan, True
        elif np.isfinite(last_sl) and c[t] < last_sl:
            brk_kind[t] = -1 if trend <= 0 else -2
            trend, last_sl = -1, np.nan
        struct[t] = trend
        if up_idx >= 0:
            ub_age[t], ub_lvl[t], ub_kind[t] = t - up_idx, up_lvl, up_kind
        if leg is not None and c[t] < leg[0]:
            leg = None
        if leg is not None:
            leg_L[t], leg_H[t] = leg
        if t >= 2 and l[t] > h[t - 2] and c[t - 1] > o[t - 1]:
            fvgs.append((h[t - 2], l[t], t))
        keep, hit = [], None
        for fb, ft, f0 in fvgs:
            if f0 == t:
                keep.append((fb, ft, f0))
                continue
            if t - f0 > 40 or c[t] < fb:
                continue
            keep.append((fb, ft, f0))
            if l[t] <= ft and c[t] >= fb:
                hit = (fb, ft)
        fvgs = keep
        if hit:
            fvg_in[t], fvg_bot[t], fvg_top[t] = True, hit[0], hit[1]
        if broke_up:
            for j in range(t - 1, max(-1, t - 11), -1):
                if c[j] < o[j]:
                    obs.append((l[j], h[j], t))
                    break
        keep, hit = [], None
        for ob_, ot_, f0 in obs:
            if t - f0 > 40 or c[t] < ob_:
                continue
            keep.append((ob_, ot_, f0))
            if t > f0 and l[t] <= ot_ and c[t] >= ob_:
                hit = (ob_, ot_)
        obs = keep
        if obs:
            poi_any[t], poi_zbot[t], poi_ztop[t] = True, obs[-1][0], obs[-1][1]
        if hit:
            poi_in[t], poi_bot[t], poi_top[t] = True, hit[0], hit[1]
        pool = [lv for pi, lv in pl_piv[-14:] if t - 80 <= pi <= t - w]
        cand = [(lv, cnt) for lv, cnt in cluster_levels(pool, tol) if cnt >= 3 and l[t] < lv and c[t] > lv]
        consol = t >= 10 and np.isfinite(at[t]) and (h[t - 10:t].max() - l[t - 10:t].min()) < 3.0 * at[t]
        if cand and consol:
            lv, cnt = max(cand)
            setup = dict(s=t, lvl=lv, cnt=cnt, low=l[t], hi=h[t - 10:t].max(), b=-1, fv=[])
        elif setup is not None:
            if t - setup["s"] > 25 or c[t] < setup["low"]:
                setup = None
            else:
                if t >= 2 and l[t] > h[t - 2] and c[t - 1] > o[t - 1]:
                    setup["fv"].append((h[t - 2], l[t]))
                if setup["b"] < 0:
                    if c[t] > setup["hi"]:
                        setup["b"] = t
                else:
                    for fb, ft in setup["fv"]:
                        if l[t] <= ft and c[t] >= fb:
                            sn_entry[t] = True
                            break
        if setup is not None:
            sn_prog[t] = 3 if sn_entry[t] else (2 if setup["b"] >= 0 else 1)
            sn_s[t], sn_b[t], sn_cnt[t], sn_lvl[t], sn_low[t] = setup["s"], setup["b"], setup["cnt"], setup["lvl"], setup["low"]
            if setup["fv"]:
                sn_fbot[t], sn_ftop[t] = setup["fv"][-1]
            if sn_entry[t]:
                setup = None
    return dict(brk_kind=brk_kind, struct=struct, ub_age=ub_age, ub_lvl=ub_lvl, ub_kind=ub_kind, leg_H=leg_H, leg_L=leg_L,
                fvg_in=fvg_in, fvg_top=fvg_top, fvg_bot=fvg_bot, poi_in=poi_in, poi_any=poi_any, poi_top=poi_top,
                poi_bot=poi_bot, poi_ztop=poi_ztop, poi_zbot=poi_zbot, sn_entry=sn_entry, sn_prog=sn_prog, sn_s=sn_s,
                sn_b=sn_b, sn_cnt=sn_cnt, sn_lvl=sn_lvl, sn_ftop=sn_ftop, sn_fbot=sn_fbot, sn_low=sn_low)


def intraday_arrays(d):
    n = len(d)
    nanf = lambda: np.full(n, np.nan)
    out = dict(is_intra=False, or_hi=nanf(), or_lo=nanf(), orb_long=np.zeros(n, bool), orb_short=np.zeros(n, bool),
               dev_ref=nanf(), dev_up=nanf(), dev_dn=nanf(), dev_long=np.zeros(n, bool), dev_short=np.zeros(n, bool))
    if n < 5:
        return out
    idx = d.index
    step = pd.Series(idx[1:] - idx[:-1]).median()
    if step >= pd.Timedelta(hours=20):
        return out
    out["is_intra"] = True
    step_m = int(round(step.total_seconds() / 60))
    ix = idx.tz_convert(IST) if idx.tz is not None else idx
    mins = (ix.hour * 60 + ix.minute).to_numpy()
    codes = pd.factorize(ix.date)[0]
    h, l, c = (d[x].to_numpy(float) for x in ("High", "Low", "Close"))
    for dc in np.unique(codes):
        pos = np.where(codes == dc)[0]
        pm = mins[pos]
        if step_m <= 15:
            in_or = (pm >= 555) & (pm < 570)
            if in_or.any():
                orh, orl = h[pos[in_or]].max(), l[pos[in_or]].min()
                after = pm >= 570
                out["or_hi"][pos[after]], out["or_lo"][pos[after]] = orh, orl
                cand = pos[after & (pm < 870)]
                up, dn = cand[c[cand] > orh], cand[c[cand] < orl]
                if len(up):
                    out["orb_long"][up[0]] = True
                if len(dn):
                    out["orb_short"][dn[0]] = True
        if step_m <= 5:
            ref_bars = pos[(pm >= 555) & (pm + step_m <= 560)]
            if len(ref_bars):
                ref = c[ref_bars[-1]]
                upv, dnv = ref * (1 + dev_pct / 100), ref * (1 - dev_pct / 100)
                aft = pm >= 560
                out["dev_ref"][pos[aft]], out["dev_up"][pos[aft]], out["dev_dn"][pos[aft]] = ref, upv, dnv
                cand = pos[aft & (pm < 900)]
                up, dn = cand[c[cand] > upv], cand[c[cand] < dnv]
                if len(up):
                    out["dev_long"][up[0]] = True
                if len(dn):
                    out["dev_short"][dn[0]] = True
    return out


def prep_strategy_data(d):
    o, h, l, c = (d[k].to_numpy(float) for k in ("Open", "High", "Low", "Close"))
    n = len(d)
    idx = np.arange(n)
    ok, ok4 = idx >= 1, idx >= 4
    rng = np.maximum(h - l, 1e-9)
    body = np.abs(c - o)
    body_eff = np.maximum(body, 0.1 * rng)
    upper, lower = h - np.maximum(o, c), np.minimum(o, c) - l
    po, pc, ph_ = np.roll(o, 1), np.roll(c, 1), np.roll(h, 1)
    green, red = c > o, c < o
    bull_engulf = ok & green & (pc < po) & (c >= po) & (o <= pc)
    hammer = ok & green & (lower >= 2 * body_eff) & (upper <= body_eff) & (c >= l + 0.6 * rng)
    bull_close = ok & green & (c > ph_) & (body >= 0.4 * rng)
    shoot = ok4 & (upper >= 2 * body_eff) & (lower <= 0.35 * body_eff) & (c <= l + 0.45 * rng) & (pc > np.roll(c, 4))
    bear_engulf = ok & red & (pc > po) & (c <= po) & (o >= pc)
    tp, vol = (h + l + c) / 3, d["Volume"].to_numpy(float)
    vwap20 = (pd.Series(tp * vol).rolling(20).sum() / pd.Series(vol).rolling(20).sum()).to_numpy()
    A = dict(ok=ok, bull_engulf=bull_engulf, hammer=hammer, bull_close=bull_close,
             bull_confirm=bull_engulf | hammer | bull_close, shoot=shoot, bear_engulf=bear_engulf, vwap20=vwap20)
    A["bull_harami"] = ok & green & (pc < po) & (o > pc) & (c < po) & (body < np.abs(po - pc))
    A["bear_harami"] = ok & red & (pc > po) & (o < pc) & (c > po) & (body < np.abs(pc - po))
    rngb = h - l
    nr7 = ok4 & (idx >= 6) & (rngb <= pd.Series(rngb).rolling(7).min().to_numpy() + 1e-12)
    nr7_prev = np.roll(nr7, 1) & ok
    A["nr7"], A["nr7_prev"] = nr7, nr7_prev
    A["nr7_up"] = nr7_prev & (c > ph_) & green
    A["nr7_lo"] = np.roll(l, 1)
    A["hh40"] = pd.Series(h).rolling(40, min_periods=10).max().to_numpy()
    A["ll40"] = pd.Series(l).rolling(40, min_periods=10).min().to_numpy()

    # Strategy #22: Shoulder + ICT (Sweep -> MSS -> FVG/OB)
    sh22_entry = np.zeros(n, dtype=bool)
    sh22_stop = np.full(n, np.nan)
    at_arr = np.nan_to_num(d["ATR14"].to_numpy(float), nan=c * 0.01)
    for i in range(15, n):
        prev_low_1 = float(np.min(l[i - 15 : i - 8]))
        prev_low_2 = float(np.min(l[i - 8 : i - 3]))
        left_sh_high = float(np.max(h[i - 12 : i - 6]))
        swept_low = (l[i - 2] < prev_low_1) and (c[i - 2] > prev_low_1)
        mss_bull = c[i - 1] > left_sh_high
        fvg_bull = (i >= 3) and (l[i - 1] > h[i - 3])
        ob_retest = (c[i] >= prev_low_2) and (fvg_bull or c[i - 2] < o[i - 2])
        if swept_low and mss_bull and ob_retest and green[i]:
            sh22_entry[i] = True
            sh22_stop[i] = min(l[i - 2], prev_low_1) - 0.15 * at_arr[i]
    A["sh22_entry"] = sh22_entry
    A["sh22_stop"] = sh22_stop

    # Strategy #23: 15m ORB + 5m Close Execution & Fakeout Filter
    orb23_entry = np.zeros(n, dtype=bool)
    orb23_stop = np.full(n, np.nan)
    va_arr = d["VolAvg20"].to_numpy(float)
    orb_hi_s = pd.Series(h).rolling(2, min_periods=1).max().to_numpy()
    orb_lo_s = pd.Series(l).rolling(2, min_periods=1).min().to_numpy()
    low3_s = pd.Series(l).rolling(3, min_periods=1).min().to_numpy()
    orb_brk = ok & green & (c > np.roll(orb_hi_s, 1)) & (vol > 0.9 * va_arr)
    for i in range(4, n):
        if orb_brk[i] and not is_fakeout_consolidating(
            c[: i + 1], h[: i + 1], l[: i + 1], float(orb_hi_s[max(0, i - 1)]), "LONG"
        ):
            orb23_entry[i] = True
            orb23_stop[i] = min(float(orb_lo_s[max(0, i - 1)]), float(low3_s[i])) - 0.2 * at_arr[i]
    A["orb23_entry"] = orb23_entry
    A["orb23_stop"] = orb23_stop

    A.update(sr_arrays(d))
    A.update(retest_arrays(d))
    A.update(smc_arrays(d))
    A.update(intraday_arrays(d))
    return A


def pattern_name(A, t):
    if A["bull_engulf"][t]:
        return "bullish engulfing candle"
    if A["bull_harami"][t]:
        return "bullish harami candle"
    if A["hammer"][t]:
        return "hammer candle"
    if A["bull_close"][t]:
        return "strong close above the previous high"
    return ""


def market_regime(d):
    c, e20, e50 = (float(d[k].iloc[-1]) for k in ("Close", "EMA20", "EMA50"))
    prev = float(d["EMA50"].iloc[-11]) if len(d) > 11 else e50
    slope = (e50 / prev - 1) * 100
    if e20 > e50 and c > e50 and slope > 0.3:
        return dict(name="UPTREND", kind="success",
                    en="EMA 20 above EMA 50 and rising. Best time to buy pullbacks at support.",
                    ta="ஏற்றம்: ஆதரவு (support) பகுதியில் வாங்கலாம்.")
    if e20 < e50 and c < e50 and slope < -0.3:
        return dict(name="DOWNTREND", kind="error",
                    en="Price is below a falling EMA 50. Avoid new buys; wait for EMA 20 to cross back above EMA 50.",
                    ta="இறக்கம்: புதிதாக வாங்க வேண்டாம்; EMA 20 மேலே செல்லும் வரை காத்திருக்கவும்.")
    return dict(name="SIDEWAYS", kind="warning",
                en="No clear trend. Buy only at clear support, sell near resistance, use smaller size. Breakouts fail often here.",
                ta="பக்கவாட்டு சந்தை: தெளிவான ஆதரவில் மட்டும் வாங்கவும்; சிறிய அளவில் மட்டும்.")


def compute_strategy(d, A, k):
    c, o, l, at = (d[x].to_numpy(float) for x in ("Close", "Open", "Low", "ATR14"))
    e20, e50, e200, rsi = (d[x].to_numpy(float) for x in ("EMA20", "EMA50", "EMA200", "RSI14"))
    v, va = d["Volume"].to_numpy(float), d["VolAvg20"].to_numpy(float)
    vw = d["VWAP"].to_numpy(float) if "VWAP" in d.columns else A["vwap20"]
    ok, up, green, low3 = A["ok"], e20 > e50, c > o, A["low3"]
    low5 = pd.Series(l).rolling(5, min_periods=1).min().to_numpy()
    sup, res = A["sup_lvl"], A["res_near"]
    below_sup = np.minimum(np.where(np.isfinite(sup), sup, np.inf), low3) - 0.25 * at
    tgt_over = None
    if k == 0:
        conds = [("EMA 20 is above EMA 50 (uptrend)", up),
                 ("Price pulled back into a support area", np.isfinite(sup)),
                 ("Bullish confirmation candle closed (engulfing / hammer / strong close)", A["bull_confirm"])]
        stop = below_sup
    elif k == 1:
        cross20 = ok & (c > e20) & (np.roll(c, 1) <= np.roll(e20, 1))
        cross_ma = ok & up & (np.roll(e20, 1) <= np.roll(e50, 1)) & (c > e20)
        conds = [("EMA 20 is above EMA 50 (uptrend)", up),
                 ("Price just crossed above EMA 20 (or EMA 20 crossed above EMA 50)", cross20 | cross_ma),
                 ("Green candle closed", green)]
        stop = low5 - 0.25 * at
    elif k == 2:
        conds = [("Market is not in a downtrend", ~((e20 < e50) & (c < e50))),
                 ("Price bounced at a support level", np.isfinite(sup)),
                 ("Bullish confirmation candle closed", A["bull_confirm"])]
        stop = below_sup
    elif k == 3:
        lvl = A["rt_lvl"]
        conds = [("Resistance was broken recently with above-average volume", np.isfinite(lvl)),
                 ("Price came back to retest the broken level and held above it", A["rt_retest"]),
                 ("Bullish confirmation candle closed", A["bull_confirm"]),
                 ("Price is above EMA 50", c > e50)]
        stop = np.minimum(np.where(np.isfinite(lvl), lvl, np.inf), low3) - 0.25 * at
    elif k == 4:
        rmin = pd.Series(rsi).shift(1).rolling(5).min().to_numpy()
        conds = [("Uptrend: EMA 20 above EMA 50 and price above EMA 50", up & (c > e50)),
                 ("RSI dipped below 40 and turned back up", ok & (rmin < 40) & (rsi > 40) & (rsi > np.roll(rsi, 1))),
                 ("Green candle closed", green)]
        stop = low5 - 0.25 * at
    elif k == 5:
        conds = [("EMA 20 is above EMA 50 (uptrend)", up),
                 ("Price dipped below VWAP and closed back above it", (l < vw) & (c > vw)),
                 ("Green candle closed", green)]
        stop = low3 - 0.25 * at
    elif k == 6:
        m, sg = d["MACD"].to_numpy(float), d["MACD_S"].to_numpy(float)
        conds = [("EMA 20 is above EMA 50 (uptrend)", up),
                 ("MACD line crossed above its signal line", ok & (m > sg) & (np.roll(m, 1) <= np.roll(sg, 1))),
                 ("Price closed above EMA 20", c > e20)]
        stop = low5 - 0.25 * at
    elif k == 7:
        sdir, sline = d["ST_DIR"].to_numpy(float), d["ST"].to_numpy(float)
        conds = [("Supertrend flipped to BUY (price closed above the Supertrend line)",
                  ok & (sdir > 0) & (np.roll(sdir, 1) < 0)),
                 ("Price is above EMA 50", c > e50),
                 ("Green candle closed", green)]
        stop = sline - 0.1 * at
    elif k == 8:
        cci = d["CCI20"].to_numpy(float)
        conds = [("Uptrend: EMA 20 above EMA 50 and price above EMA 50", up & (c > e50)),
                 ("CCI was below -100 and moved back up through -100 (momentum returning)",
                  ok & (np.roll(cci, 1) <= -100) & (cci > -100)),
                 ("Green candle closed", green)]
        stop = low5 - 0.25 * at
    elif k == 9:
        bbl = d["BB_L"].to_numpy(float)
        conds = [("EMA 20 is above EMA 50 (uptrend)", up),
                 ("Price dipped to the lower Bollinger band and closed back inside", (l <= bbl) & (c > bbl)),
                 ("Green candle closed", green)]
        stop = low3 - 0.25 * at
    elif k == 10:
        sdir, sline, cci = (d[x].to_numpy(float) for x in ("ST_DIR", "ST", "CCI20"))
        conds = [("Trend: Supertrend is BUY and EMA 20 is above EMA 50", (sdir > 0) & up),
                 ("Momentum: RSI between 50 and 68 and rising", (rsi >= 50) & (rsi <= 68) & (rsi > np.roll(rsi, 1))),
                 ("Momentum: CCI just crossed above 0", ok & (np.roll(cci, 1) <= 0) & (cci > 0)),
                 ("Green candle closed", green)]
        stop = np.minimum(sline, low5) - 0.1 * at
    elif k == 11:
        # Upgraded #12: True Fibonacci Golden Pocket (0.618-0.65) & OTE (0.618-0.786) + Trend/RSI/Vol
        legH, legL = A["leg_H"], A["leg_L"]
        R_ = legH - legL
        valid_imp = np.isfinite(R_) & (R_ >= 2.0 * at)
        in_ote = valid_imp & (l <= legH - 0.618 * R_) & (c >= legH - 0.786 * R_) & (c <= legH - 0.50 * R_)
        rsi_ok = (rsi >= 35.0) & (rsi <= 58.0) & (rsi >= np.roll(rsi, 1))
        vol_vw_ok = (v >= 1.05 * va) & (c >= np.minimum(vw, e20))
        conds = [("Clear impulse up-leg (>= 2x ATR) & EMA 20 > EMA 50 & Price > EMA 200", valid_imp & up & (c > e200)),
                 ("Price pulled back into Golden Pocket / OTE zone (0.618–0.786)", in_ote),
                 ("RSI reset (35–58 rising) + Volume >= 1.05x avg + VWAP/EMA20 reclaim", rsi_ok & vol_vw_ok),
                 ("Bullish confirmation candle closed", A["bull_confirm"])]
        stop = np.minimum(legH - 0.786 * R_, low3) - 0.25 * at
        tgt_over = c + 2.5 * np.maximum(c - stop, c * 0.004)
    elif k == 12:
        hh, ll = A["hh40"], A["ll40"]
        eq = (hh + ll) / 2
        conds = [("Structure turned bullish recently (BOS / CHoCH up in the last 20 bars)", A["ub_age"] <= 20),
                 ("Price is in DISCOUNT (below the 50% equilibrium of the range)", c < eq),
                 ("Bullish confirmation candle closed", A["bull_confirm"])]
        stop = low5 - 0.25 * at
        tgt_over = hh
    elif k == 13:
        conds = [("Price closed above the opening-range high (9:15–9:30 high)", A["orb_long"]),
                 ("Trending: price above VWAP and EMA 20 above EMA 50", (c > vw) & up)]
        stop = (A["or_hi"] + A["or_lo"]) / 2
    elif k == 14:
        conds = [(f"Price closed above the 9:20 close + {dev_pct:g}%", A["dev_long"]),
                 ("Trending: EMA 20 above EMA 50 and price above VWAP", up & (c > vw))]
        stop = A["dev_ref"]
        tgt_over = c + dev_rr * (c - stop)
    elif k == 15:
        pr = A["sn_prog"]
        conds = [("Rule 1 — BOS: price closed above the consolidation high after the sweep", pr >= 2),
                 ("Rule 2 — Consolidation (tight range) before the sweep", pr >= 1),
                 ("Rule 3 — Liquidity sweep of a line touched 3+ times (equal lows), closed back above", pr >= 1),
                 ("Rule 4 — Price came back inside the fair value gap (FVG)", pr >= 3)]
        stop = A["sn_low"] - 0.1 * at
        tgt_over = c + 3 * (c - stop)
    elif k == 16:
        hh, ll = A["hh40"], A["ll40"]
        conds = [("Bullish engulfing or bullish harami candle closed", A["bull_engulf"] | A["bull_harami"]),
                 ("At a support area or in the discount half of the range", np.isfinite(sup) | (c < (hh + ll) / 2)),
                 ("Market is not in a downtrend", ~((e20 < e50) & (c < e50)))]
        stop = np.minimum(l, np.roll(l, 1)) - 0.25 * at
    elif k == 17:
        conds = [("Yesterday's candle was the narrowest of the last 7 (NR7)", A["nr7_prev"]),
                 ("Price broke above the NR7 high with a green candle", A["nr7_up"]),
                 ("Price is above EMA 50 (not a downtrend)", c > e50)]
        stop = A["nr7_lo"] - 0.1 * at
    elif k == 18:
        conds = [("A bullish structure break left an order block (last down candle before the push)", A["poi_any"]),
                 ("Price returned into the order-block zone and held", A["poi_in"]),
                 ("Bullish confirmation candle closed", A["bull_confirm"])]
        stop = A["poi_bot"] - 0.25 * at
    elif k == 19:
        lvl_, age_ = A["ub_lvl"], A["ub_age"]
        conds = [("Bullish BOS / CHoCH happened in the last 12 bars", (age_ >= 1) & (age_ <= 12)),
                 ("Price came back to retest the broken level and held above it", (l <= lvl_ + 0.3 * at) & (c > lvl_)),
                 ("Bullish confirmation candle closed", A["bull_confirm"])]
        stop = np.minimum(lvl_, low3) - 0.25 * at
    elif k == 20:
        pool = A["sup_lvl"]
        touches = A["sup_cnt"]
        swept = np.isfinite(pool) & (touches >= 2) & (l < pool - 0.10 * at) & (c > pool)
        conds = [("A repeated liquidity level exists (2+ prior support touches)", np.isfinite(pool) & (touches >= 2)),
                 ("Price swept below equal lows and closed back above the liquidity level", swept),
                 ("Bullish confirmation candle closed after the sweep", A["bull_confirm"]),
                 ("Price is above EMA 50 (avoid bearish market)", c > e50)]
        stop = np.minimum(l, pool) - 0.15 * at
    elif k == 21:
        # Strategy #22: Shoulder + ICT (Sweep -> MSS -> FVG/OB)
        conds = [("Liquidity sweep below prior swing low + Market Structure Shift (MSS) up", A["sh22_entry"]),
                 ("FVG / Order-Block retest + Green confirmation candle", A["sh22_entry"] & green)]
        stop = np.where(np.isfinite(A["sh22_stop"]), A["sh22_stop"], low3 - 0.25 * at)
        tgt_over = c + 2.0 * np.maximum(c - stop, c * 0.004)
    elif k == 22:
        # Strategy #23: 15m ORB + 5m Close Execution & Fakeout Filter
        conds = [("15m Opening Range Breakout with 5m candle close above range + volume", A["orb23_entry"]),
                 ("Passed Fakeout / Consolidation Filter (no tight trap)", A["orb23_entry"] & green)]
        stop = np.where(np.isfinite(A["orb23_stop"]), A["orb23_stop"], low3 - 0.25 * at)
        tgt_over = c + 2.0 * np.maximum(c - stop, c * 0.004)
    else:
        conds = [("EMA 20 above EMA 50", up), ("Price above EMA 20", c > e20),
                 ("RSI between 45 and 68", (rsi >= 45) & (rsi <= 68)), ("Volume above 20-day average", v > va)]
        stop = c - np.clip(1.5 * at, 0.005 * c, 0.03 * c)

    risk = c - stop
    target = c + 2 * risk if tgt_over is None else tgt_over
    if k < len(STRAT_NAMES):
        rp = risk / c * 100
        conds.append(("Stop-loss below the setup is a sensible distance away", (rp >= (0.08 if A["is_intra"] else 0.3)) & (rp <= 8)))
        if k in DIRECT_KS:
            conds.append(("Reward : Risk is at least 1 : 2", (target - c) >= 2 * risk - 1e-9))
        else:
            conds.append(("Reward : Risk is at least 1 : 2 (no resistance too close)",
                          ~np.isfinite(res) | ((res - c) >= 2 * risk)))
        if k == 2:
            target = np.where(np.isfinite(res), res, target)
    entry = np.logical_and.reduce([x for _, x in conds])
    return dict(k=k, conds=conds, stop=stop, target=target, entry=entry)


def reason_text(S, A, d, t):
    k = S["k"]
    c, e20, e50, rsi = (float(d[x].iloc[t]) for x in ("Close", "EMA20", "EMA50", "RSI14"))
    stop, tgt = float(S["stop"][t]), float(S["target"][t])
    pat = pattern_name(A, t) or "bullish candle"
    sup, cnt, kind = A["sup_lvl"][t], int(A["sup_cnt"][t]), A["sup_kind"][t]
    lvl = A["rt_lvl"][t]
    vw = float(d["VWAP"].iloc[t]) if "VWAP" in d.columns else float(A["vwap20"][t])
    sup_txt = "EMA 50" if kind == 2 else f"{cnt} touches"
    cci_, st_ = float(d["CCI20"].iloc[t]), float(d["ST"].iloc[t])
    legH, legL = A["leg_H"][t], A["leg_L"][t]
    R_ = legH - legL
    fr = min((0.5, 0.618, 0.705, 0.786), key=lambda x: abs((legH - c) / R_ - x)) if np.isfinite(R_) and R_ > 0 else 0.618
    hh_, orh, ref, dup = A["hh40"][t], A["or_hi"][t], A["dev_ref"][t], A["dev_up"][t]
    snc, snl, snt, snb = A["sn_cnt"][t], A["sn_lvl"][t], A["sn_ftop"][t], A["sn_fbot"][t]
    nr_hi = float(np.roll(d["High"].to_numpy(float), 1)[t])
    pot, pob, ubl, ubk = A["poi_top"][t], A["poi_bot"][t], A["ub_lvl"][t], A["ub_kind"][t]
    base = {0: f"Uptrend (EMA20 ₹{e20:,.2f} > EMA50 ₹{e50:,.2f}) + pullback to support ₹{sup:,.2f} ({sup_txt}) + {pat}",
            1: f"Price crossed above EMA 20 (₹{e20:,.2f}) while EMA 20 > EMA 50 (uptrend)",
            2: f"Bounce at support ₹{sup:,.2f} ({sup_txt}) + {pat}; target = next resistance",
            3: f"Broke resistance ₹{lvl:,.2f} with volume, then retested it and held + {pat}",
            4: f"RSI dipped below 40 and turned up (now {rsi:.0f}) in an uptrend",
            5: f"Price dipped below VWAP (₹{vw:,.2f}) and closed back above it in an uptrend",
            6: "MACD crossed above its signal line in an uptrend (EMA 20 > EMA 50)",
            7: f"Supertrend flipped to BUY (line ₹{st_:,.2f}) and price is above EMA 50",
            8: f"CCI came back up through -100 (now {cci_:.0f}) in an uptrend — momentum returning",
            9: "Price dipped to the lower Bollinger band and closed back inside, in an uptrend",
            10: f"Trend + momentum agree: Supertrend BUY, EMA 20 > EMA 50, RSI {rsi:.0f} rising, CCI crossed above 0",
            11: f"Golden Pocket / OTE ({fr:g} Fib of ₹{legL:,.2f}→₹{legH:,.2f}) + EMA200 uptrend + RSI/Vol/VWAP + {pat}",
            12: f"Price is in the DISCOUNT half after a bullish BOS/CHoCH + {pat}; target = range high ₹{hh_:,.2f}",
            13: f"Closed above the opening-range high ₹{orh:,.2f} (9:15–9:30) while above VWAP in an uptrend",
            14: f"Closed above the 9:20 close ₹{ref:,.2f} + {dev_pct:g}% = ₹{dup:,.2f} in an uptrend; target {dev_rr}R",
            15: f"Sniper: consolidation → liquidity sweep of a {int(snc)}-touch line ₹{snl:,.2f} → BOS → FVG ₹{snb:,.2f}–₹{snt:,.2f}",
            16: f"{pat.capitalize()} at support / in the discount half of the range, market not in a downtrend",
            17: f"NR7 breakout: closed above the narrow-range candle high ₹{nr_hi:,.2f} in a market that is not falling",
            18: f"Returned into the order block ₹{pob:,.2f}–₹{pot:,.2f} after a bullish break and held + {pat}",
            19: f"Bullish {'BOS' if ubk == 1 else 'CHoCH'} at ₹{ubl:,.2f}; the retest held + {pat}",
            20: f"Equal lows swept at ₹{sup:,.2f} ({sup_txt}) and closed back above + {pat}",
            21: f"Shoulder + ICT: liquidity sweep → Market Structure Shift (MSS) → FVG/Order-Block retest + {pat}",
            22: f"15m ORB + 5m Close Execution: breakout confirmed with fakeout consolidation filter passed",
            len(STRAT_NAMES): "Quick screen: EMA20 > EMA50, price > EMA20, RSI 45–68, volume above average"}[k]
    rr = (tgt - c) / (c - stop) if c > stop else float("nan")
    return f"{base}. Stop ₹{stop:,.2f} · Target ₹{tgt:,.2f} · R:R 1:{rr:.1f}"


def strategy_last(d, A, S):
    t = len(d) - 1
    checks = [(lab, bool(arr[t])) for lab, arr in S["conds"]]
    c, stop, tgt = float(d["Close"].iloc[t]), float(S["stop"][t]), float(S["target"][t])
    ok = bool(np.isfinite(stop) and stop < c)
    sig = bool(S["entry"][t])
    return dict(signal=sig, checks=checks, entry=c, stop=stop if ok else np.nan, target=tgt if ok else np.nan,
                rr=(tgt - c) / (c - stop) if ok else np.nan, reason=reason_text(S, A, d, t) if sig else "",
                missing=[lab for lab, v in checks if not v])


_FLIP = [("dipped below", "spiked above"), ("turned back up", "turned back down"), ("up through", "down through"),
         ("above", "below"), ("Above", "Below"), ("uptrend", "downtrend"), ("Uptrend", "Downtrend"), ("bullish", "bearish"),
         ("Bullish", "Bearish"), ("support", "resistance"), ("Support", "Resistance"), ("BUY", "SELL"), ("Green", "Red"),
         ("green", "red"), ("lower", "upper"), ("DISCOUNT", "PREMIUM"), ("equal lows", "equal highs"), ("rising", "falling"),
         ("-100", "+100"), ("down-leg", "up-leg"), ("narrowest", "narrowest"), ("up-leg", "down-leg")]
_FLIPMAP = {}
for _a, _b in _FLIP:
    _FLIPMAP.setdefault(_a, _b)
    _FLIPMAP.setdefault(_b, _a)
_FLIPRE = re.compile("|".join(re.escape(x) for x in sorted(_FLIPMAP, key=len, reverse=True)))


def flip_label(lab: str) -> str:
    return _FLIPRE.sub(lambda m: _FLIPMAP[m.group(0)], lab)


def dev_short(d, A):
    c = d["Close"].to_numpy(float)
    e20, e50 = d["EMA20"].to_numpy(float), d["EMA50"].to_numpy(float)
    vw = d["VWAP"].to_numpy(float) if "VWAP" in d.columns else A["vwap20"]
    conds = [(f"Price closed below the 9:20 close − {dev_pct:g}%", A["dev_short"]),
             ("Trending down: EMA 20 below EMA 50 and price below VWAP", (e20 < e50) & (c < vw))]
    stop = A["dev_ref"]
    target = c - dev_rr * (stop - c)
    return dict(k=DEV_K, conds=conds, stop=stop, target=target, entry=np.logical_and.reduce([x for _, x in conds]))


def compute_short(d, intraday, A):
    K = float(d["High"].max() + d["Low"].min())
    m = pd.DataFrame({"Open": K - d["Open"], "High": K - d["Low"], "Low": K - d["High"], "Close": K - d["Close"],
                      "Volume": d["Volume"]}, index=d.index)
    dm = add_indicators(m, intraday)
    Am = prep_strategy_data(dm)
    out = {}
    for k in range(len(STRAT_NAMES)):
        if k == DEV_K:
            out[k] = dev_short(d, A)
            continue
        S = compute_strategy(dm, Am, k)
        out[k] = dict(k=k, conds=[(flip_label(lab), arr) for lab, arr in S["conds"]], stop=K - S["stop"],
                      target=K - S["target"], entry=S["entry"])
    return out


def short_last(d, S):
    t = len(d) - 1
    checks = [(lab, bool(arr[t])) for lab, arr in S["conds"]]
    c, stop, tgt = float(d["Close"].iloc[t]), float(S["stop"][t]), float(S["target"][t])
    ok = bool(np.isfinite(stop) and np.isfinite(tgt) and stop > c > tgt)
    return dict(signal=bool(S["entry"][t]) and ok, checks=checks, entry=c, stop=stop if ok else np.nan,
                target=tgt if ok else np.nan, rr=(c - tgt) / (stop - c) if ok else np.nan,
                missing=[lab for lab, v in checks if not v])


def simulate(d, S, cost_pct=0.0, max_hold=20):
    o, h, l, c, e50 = (d[x].to_numpy(float) for x in ("Open", "High", "Low", "Close", "EMA50"))
    entry, stop, target = S["entry"], S["stop"], S["target"]
    n, i, trades = len(d), 0, []
    while i < n - 1:
        if not entry[i]:
            i += 1
            continue
        e, st_, tg = o[i + 1], stop[i], target[i]
        if not (np.isfinite(st_) and np.isfinite(tg) and st_ < e < tg):
            i += 1
            continue
        j, xp, why = i + 1, None, ""
        while j < n:
            if o[j] <= st_:
                xp, why = o[j], "Stop hit"
                break
            if l[j] <= st_:
                xp, why = st_, "Stop hit"
                break
            if h[j] >= tg:
                xp, why = tg, "Target hit — take profit"
                break
            if j > i + 1 and c[j] < e50[j]:
                xp, why = c[j], "Trend break (closed below EMA 50)"
                break
            if j - (i + 1) >= max_hold:
                xp, why = c[j], "Time exit"
                break
            j += 1
        is_open = xp is None
        if is_open:
            j, xp, why = n - 1, c[-1], "Still open"
        ret = (xp / e - 1) * 100 - cost_pct
        trades.append(dict(sig=i, entry_idx=i + 1, entry=e, stop=st_, target=tg, exit_idx=j, exit=xp, why=why,
                           open=is_open, ret=ret, r=ret / ((e - st_) / e * 100)))
        if is_open:
            break
        i = j
    return trades


def sr_levels_now(d, w=5, lookback=250):
    h, l, c, at = (d[x].to_numpy(float) for x in ("High", "Low", "Close", "ATR14"))
    n = len(d)
    lo_i = max(w, n - lookback)
    pool = ([h[i] for i in range(lo_i, n - w) if h[i] >= h[i - w:i + w + 1].max()]
            + [l[i] for i in range(lo_i, n - w) if l[i] <= l[i - w:i + w + 1].min()])
    tol = 0.6 * at[-1] if np.isfinite(at[-1]) else c[-1] * 0.01
    groups = cluster_levels(pool, tol)
    return {"sup": sorted([g for g in groups if g[0] < c[-1] * 0.999], key=lambda g: -g[0]),
            "res": sorted([g for g in groups if g[0] > c[-1] * 1.001], key=lambda g: g[0])}


def build_overlays(d, A, S, trades, zones, k, show_sr=False, show_hist=False, show_warn=False, plan=None, view_n=120,
                   short_plan=None, show_struct=False):
    ov = {"zones": [], "hlines": [], "lines": [], "markers": [], "notes": [], "plan": plan}
    idx = d.index
    i0 = max(0, len(d) - view_n)
    at = float(d["ATR14"].iloc[-1]) if np.isfinite(d["ATR14"].iloc[-1]) else float(d["Close"].iloc[-1]) * 0.01
    if show_sr:
        for lv, cnt in zones["sup"][:2]:
            ov["zones"].append((lv - 0.4 * at, lv + 0.4 * at, "#16a34a", f"Support ₹{lv:,.2f} · {cnt} touches"))
        for lv, cnt in zones["res"][:2]:
            ov["zones"].append((lv - 0.4 * at, lv + 0.4 * at, "#dc2626", f"Resistance ₹{lv:,.2f} · {cnt} touches"))
        if k == 3:
            fin = np.where(np.isfinite(A["rt_lvl"][-15:]))[0]
            if len(fin):
                t = len(d) - 15 + fin[-1]
                ov["hlines"].append((float(A["rt_lvl"][t]), "#a855f7", f"Breakout level ₹{A['rt_lvl'][t]:,.2f}", "dash"))
    if show_hist:
        for tr in trades:
            i, j = tr["sig"], tr["exit_idx"]
            if i < i0:
                continue
            ov["markers"].append(dict(x=idx[i], y=float(d["Low"].iloc[i]) - 0.7 * at, symbol="triangle-up", color="#16a34a",
                                      text="BUY", pos="bottom center", size=14, hover="BUY — " + reason_text(S, A, d, i)))
            if not tr["open"] and j >= i0:
                w = tr["why"]
                col, txt = (("#f59e0b", "SELL +profit") if w.startswith("Target") else
                            ("#dc2626", "STOP") if w.startswith("Stop") else
                            ("#f97316", "EXIT") if w.startswith("Trend") else ("#64748b", "TIME EXIT"))
                ov["markers"].append(dict(x=idx[j], y=float(d["High"].iloc[j]) + 0.7 * at, symbol="triangle-down", color=col,
                                          text=txt, pos="top center", size=14,
                                          hover=f"{w} — sold ≈ ₹{tr['exit']:,.2f} ({tr['ret']:+.1f}%)"))
    if S["entry"][-1]:
        ov["markers"].append(dict(x=idx[-1], y=float(d["Low"].iloc[-1]) - 0.7 * at, symbol="triangle-up", color="#16a34a",
                                  text="BUY", pos="bottom center", size=18,
                                  hover="BUY today — " + reason_text(S, A, d, len(d) - 1)))
    for i in np.where(A["shoot"] | A["bear_engulf"])[0]:
        if i < i0 or not (show_warn or i == len(d) - 1):
            continue
        nm = "Shooting star" if A["shoot"][i] else "Bearish engulfing"
        ov["markers"].append(dict(x=idx[i], y=float(d["High"].iloc[i]) + 0.7 * at, symbol="triangle-down", color="#f97316",
                                  text=nm, pos="top center", size=12,
                                  hover=f"{nm}: buyers failed at the high."))
    if k == 5:
        vw = d["VWAP"] if "VWAP" in d.columns else pd.Series(A["vwap20"], index=idx)
        ov["lines"].append(("VWAP", vw.iloc[i0:], "#a855f7"))
    if k in (7, 10):
        ov["lines"].append(("Supertrend", d["ST"].iloc[i0:], "#14b8a6"))
    t = len(d) - 1
    if k == 11 and np.isfinite(A["leg_H"][t]):
        H_, L_ = float(A["leg_H"][t]), float(A["leg_L"][t])
        R_ = H_ - L_
        ov["zones"].append((H_ - 0.786 * R_, H_ - 0.618 * R_, "#a855f7", "Golden Pocket / OTE 0.618–0.786"))
        for r_, nm in ((0.5, "0.50"), (0.618, "0.618 golden"), (0.786, "0.786")):
            ov["hlines"].append((H_ - r_ * R_, "#a855f7", f"Fib {nm} ₹{H_ - r_ * R_:,.2f}", "dot"))
        ov["hlines"].append((H_, "#64748b", f"Leg high ₹{H_:,.2f}", "dash"))
        ov["hlines"].append((L_, "#64748b", f"Leg low ₹{L_:,.2f}", "dash"))
    if k in (12, 16) and np.isfinite(A["hh40"][t]):
        hh, ll = float(A["hh40"][t]), float(A["ll40"][t])
        eq = (hh + ll) / 2
        ov["zones"].append((eq, hh, "#dc2626", "PREMIUM (sell zone)"))
        ov["zones"].append((ll, eq, "#16a34a", "DISCOUNT (buy zone)"))
        ov["hlines"].append((eq, "#64748b", f"Equilibrium 50% ₹{eq:,.2f}", "dash"))
    if k == 13 and np.isfinite(A["or_hi"][t]):
        ov["hlines"].append((float(A["or_hi"][t]), "#16a34a", f"Opening range high ₹{A['or_hi'][t]:,.2f}", "dash"))
        ov["hlines"].append((float(A["or_lo"][t]), "#dc2626", f"Opening range low ₹{A['or_lo'][t]:,.2f}", "dash"))
    if k == 14 and np.isfinite(A["dev_ref"][t]):
        ov["hlines"].append((float(A["dev_up"][t]), "#16a34a", f"9:20 close + {dev_pct:g}% ₹{A['dev_up'][t]:,.2f}", "dash"))
        ov["hlines"].append((float(A["dev_ref"][t]), "#64748b", f"9:20 close ₹{A['dev_ref'][t]:,.2f}", "dot"))
        ov["hlines"].append((float(A["dev_dn"][t]), "#dc2626", f"9:20 close − {dev_pct:g}% ₹{A['dev_dn'][t]:,.2f}", "dash"))
    if k == 15:
        act = np.where(A["sn_prog"] >= 1)[0]
        if len(act) and act[-1] >= len(d) - 40:
            j = act[-1]
            s_, b_ = int(A["sn_s"][j]), int(A["sn_b"][j])
            ov["hlines"].append((float(A["sn_lvl"][j]), "#f59e0b", f"Liquidity line ({int(A['sn_cnt'][j])} touches) ₹{A['sn_lvl'][j]:,.2f}", "dash"))
            ov["markers"].append(dict(x=idx[s_], y=float(d["Low"].iloc[s_]) - 0.7 * at, symbol="diamond", color="#f59e0b",
                                      text="Sweep", pos="bottom center", size=13, hover="Liquidity sweep"))
            if b_ >= 0:
                ov["markers"].append(dict(x=idx[b_], y=float(d["High"].iloc[b_]) + 0.7 * at, symbol="diamond", color="#2563eb",
                                          text="BOS", pos="top center", size=13, hover="Break of structure"))
            if np.isfinite(A["sn_ftop"][j]):
                ov["zones"].append((float(A["sn_fbot"][j]), float(A["sn_ftop"][j]), "#2563eb", "FVG (fair value gap)"))
    if k == 17:
        nz = np.where(A["nr7"])[0]
        if len(nz) and nz[-1] >= len(d) - 10:
            j = nz[-1]
            ov["hlines"].append((float(d["High"].iloc[j]), "#16a34a", f"NR7 high ₹{d['High'].iloc[j]:,.2f}", "dash"))
            ov["hlines"].append((float(d["Low"].iloc[j]), "#dc2626", f"NR7 low ₹{d['Low'].iloc[j]:,.2f}", "dash"))
    if k == 18 and np.isfinite(A["poi_ztop"][t]):
        ov["zones"].append((float(A["poi_zbot"][t]), float(A["poi_ztop"][t]), "#2563eb", "POI — order block"))
    if show_struct or k in (19, 21):
        for i in np.where(A["brk_kind"] != 0)[0]:
            if i < i0:
                continue
            kd = A["brk_kind"][i]
            nm = "BOS" if abs(kd) == 1 else "CHoCH"
            up_ = kd > 0
            ov["markers"].append(dict(x=idx[i], y=float(d["High" if not up_ else "Low"].iloc[i]) + (0.7 if not up_ else -0.7) * at,
                                      symbol="diamond", color="#2563eb" if abs(kd) == 1 else "#f97316",
                                      text=nm + (" ↑" if up_ else " ↓"), pos="top center" if not up_ else "bottom center", size=11,
                                      hover="Structure shift"))
    if short_plan:
        for nm, y, col in (("SELL stop", short_plan["stop"], "#dc2626"), ("SELL target", short_plan["target"], "#16a34a")):
            ov["hlines"].append((float(y), col, f"{nm} ₹{y:,.2f}", "dash"))
        ov["markers"].append(dict(x=idx[-1], y=float(d["High"].iloc[-1]) + 0.7 * at, symbol="triangle-down", color="#dc2626",
                                  text="SELL setup", pos="top center", size=18, hover="Bearish (short) setup today"))
    return ov


def buy_decision(signal: bool, chg: float, rsi: float, regime: str, exit_sig: str = "HOLD", econ=None,
                 hist_n: int = 0, hist_r: float = 0.0, ext: float = 0.0):
    if not signal:
        return "⏳ WAIT", "no strategy setup yet", "wait"
    if mkt_filter and nifty_name == "DOWNTREND":
        return "⏳ WAIT", "Nifty 50 is in a downtrend — most stocks fall together with the market", "warning"
    if econ is not None and (econ["net"] < max(5.0, 2.0 * econ["charges"])
                             or econ["charges"] > 0.30 * max(econ["gross"], 1e-9)):
        return ("❌ DO NOT BUY", f"target profit after charges is too small (gross ₹{econ['gross']:,.2f}, "
                                 f"charges ₹{econ['charges']:,.2f}, net ₹{econ['net']:,.2f}). "
                                 "Need a larger realistic target / trade amount.", "error")
    if regime == "SIDEWAYS":
        return "⚠️ BUY (careful)", "sideways market — small size, take profit quickly near resistance", "warning"
    return "✅ BUY", "all the rules agree", "success"


def plan_boxes(price, zone_lo, zone_hi, stop, target):
    def box(bg, title, big, small):
        return (f'<div style="flex:1;min-width:150px;background:{bg};border-radius:12px;padding:12px 14px">'
                f'<div style="font-size:0.8rem;color:#fff !important">{title}</div>'
                f'<div style="font-size:1.4rem;font-weight:800;color:#fff !important">{big}</div>'
                f'<div style="font-size:0.85rem;color:#fff !important">{small}</div></div>')
    html = ('<div class="plan" style="display:flex;gap:10px;flex-wrap:wrap;margin:6px 0">'
            + box("#2563eb", "🔵 BUY", f"₹{price:,.2f}", f"buy zone ₹{zone_lo:,.2f}–₹{zone_hi:,.2f}")
            + box("#dc2626", "🔴 STOP-LOSS — sell if it falls here", f"₹{stop:,.2f}", f"{(stop / price - 1) * 100:+.1f}%")
            + box("#16a34a", "🟢 TARGET — sell to take profit", f"₹{target:,.2f}", f"{(target / price - 1) * 100:+.1f}%")
            + "</div>")
    st.markdown(html, unsafe_allow_html=True)


# ----------------------------------------------------------------------------
# Scanner (Background Thread on all 23 Strategies)
# ----------------------------------------------------------------------------
def scan_impl(tickers: tuple, per: str, itv: str, intraday: bool) -> pd.DataFrame:
    rows = []
    try:
        raw = yf.download(list(tickers), period=per, interval=itv, auto_adjust=True, progress=False,
                          threads=True, group_by="ticker")
    except Exception:
        return pd.DataFrame()
    for tk in tickers:
        try:
            d = extract(raw, tk)
            if d is None:
                continue
            d = d.dropna(subset=["Close"])
            if intraday and not d.empty:
                ix = pd.DatetimeIndex(d.index)
                now_ts = pd.Timestamp(now_ist())
                if ix.tz is None:
                    now_ts = now_ts.tz_localize(None)
                else:
                    now_ts = now_ts.tz_convert(ix.tz)
                d = d.loc[(ix + pd.Timedelta(minutes=5)) <= now_ts]
                if d.empty:
                    continue
                last_ts = pd.Timestamp(d.index[-1])
                compare_now = now_ts
                if last_ts.tzinfo is None and compare_now.tzinfo is not None:
                    last_ts = last_ts.tz_localize(compare_now.tz)
                elif last_ts.tzinfo is not None and compare_now.tzinfo is None:
                    compare_now = compare_now.tz_localize(last_ts.tz)
                age = compare_now - last_ts
                if age < pd.Timedelta(0) or age > pd.Timedelta(minutes=12):
                    continue
            if len(d) < 80:
                continue
            d = add_indicators(d, intraday)
            e = evaluate(d)
            A = prep_strategy_data(d)
            reg = market_regime(d)
            t = len(d) - 1
            hits, near = [], None
            for k in range(len(STRAT_NAMES)):
                S = compute_strategy(d, A, k)
                if (S["entry"][t] and
                        valid_long_plan(float(e["price"]), float(S["stop"][t]), float(S["target"][t]), intraday)):
                    hits.append((k, S))
                elif near is None and reg["name"] != "DOWNTREND":
                    miss = [lab for lab, arr in S["conds"] if not arr[t]]
                    if len(miss) == 1:
                        near = (STRAT_NAMES[k], miss[0])
            hist = {}
            for k, S in hits:
                done = [x for x in simulate(d, S, cost_pct=0.2) if not x["open"]]
                hist[k] = (len(done), float(np.mean([x["r"] for x in done])) if done else 0.0,
                           float(np.mean([x["ret"] > 0 for x in done]) * 100) if done else np.nan)
            prev = float(d["Close"].iloc[-2])
            vr = e["vol_ratio"] if pd.notna(e["vol_ratio"]) else 0.0
            sup_c = float(A["sup_cnt"][t]) if np.isfinite(A["sup_lvl"][t]) else 0.0
            k0, S0 = (max(hits, key=lambda h: (hist[h[0]][1] * min(hist[h[0]][0], 3) / 3, -h[0])) if hits else (-1, None))
            hn, hr, hw = hist[k0] if hits else (0, 0.0, np.nan)
            score = (len(hits) * 2 + min(vr, 3.0) + (1.5 if reg["name"] == "UPTREND" else 0.0) + min(sup_c, 3) * 0.3
                     + float(np.clip(hr, -1, 2)) * min(hn, 4) / 4 * 1.5)
            row = {"Ticker": tk, "Price": e["price"], "Chg %": (e["price"] / prev - 1) * 100, "RSI": e["rsi"],
                   "Vol ×avg": vr, "Market": reg["name"], "N": len(hits),
                   "Signal": "BUY WATCH" if hits else "WAIT / NO TRADE", "Exit": e["exit_sig"], "Score": score,
                   "Turnover": avg_turnover(d), "Near": near[0] if near else "", "Missing": near[1] if near else "",
                   "Strategy": "", "Strategies": "", "Why": "", "K": -1, "Stop": np.nan, "Target": np.nan,
                   "HistN": hn, "HistR": hr, "HistWin": hw, "Ext": (e["price"] - e["ema20"]) / max(e["atr"], 1e-9),
                   "RuleChecks": [], "RuleSets": [], "CoreRulesPassed": 0, "CoreRulesTotal": 0}
            if hits:
                rule_checks = [(lab, bool(arr[t])) for lab, arr in S0["conds"]]
                core_checks = rule_checks[:-2]
                row.update(K=k0, Strategy=STRAT_NAMES[k0], Strategies=", ".join(STRAT_NAMES[k] for k, _ in hits),
                           Why=reason_text(S0, A, d, t), Stop=float(S0["stop"][t]), Target=float(S0["target"][t]),
                           RuleChecks=rule_checks, RuleSets=pack_strategy_rule_sets(hits, t),
                           CoreRulesPassed=sum(ok for _, ok in core_checks),
                           CoreRulesTotal=len(core_checks))
            rows.append(row)
        except Exception:
            continue
    return pd.DataFrame(rows)


@st.cache_resource
def scanner_state() -> dict:
    return {"cfg": None, "key": None, "results": {}, "event": threading.Event(),
            "started": False, "progress": (0, 0), "error": None}


def _scan_worker(stt: dict):
    while True:
        cfg = stt["cfg"]
        wait = 5
        if cfg and cfg["enabled"]:
            modes = [True, False] if cfg.get("both") else [cfg["intraday"]]
            tks, aborted = cfg["tickers"], False
            try:
                for intr in modes:
                    per, itv = ("5d", "5m") if intr else ("1y", "1d")
                    parts = []
                    for i in range(0, len(tks), 40):
                        if stt["cfg"] is not cfg:
                            aborted = True
                            break
                        parts.append(scan_impl(tuple(tks[i:i + 40]), per, itv, intr))
                        stt["progress"] = (min(i + 40, len(tks)), len(tks))
                    if aborted:
                        break
                    good = [x for x in parts if not x.empty]
                    stt["results"][intr] = {"df": pd.concat(good, ignore_index=True) if good else pd.DataFrame(),
                                            "time": now_ist(), "n": len(tks)}
                if not aborted:
                    stt["error"] = None
            except Exception as ex:
                stt["error"] = str(ex)
            wait = 0 if aborted else (cfg["every"] * 60 if market_open() else 1800)
        if wait > 0:
            stt["event"].wait(timeout=wait)
        stt["event"].clear()


st_scan = scanner_state()
if not st_scan["started"]:
    st_scan["started"] = True
    threading.Thread(target=_scan_worker, args=(st_scan,), daemon=True).start()
scan_tickers = (uni_board.assign(_m=uni_board["Board"] != "Main Board")
                .sort_values(["_m", "Symbol"])["Ticker"].head(scan_size).tolist())
_key = (tuple(scan_tickers), None if is_both else is_intraday, is_both, scan_every, auto_scan)
if st_scan["key"] != _key:
    st_scan["key"] = _key
    st_scan["cfg"] = {"tickers": scan_tickers, "intraday": is_intraday, "both": is_both,
                      "every": scan_every, "enabled": auto_scan}
    st_scan["event"].set()
scan_res = st_scan["results"].get(is_intraday)
meta = universe.set_index("Ticker")[["Symbol", "Name", "Board", "Series"]]


# ----------------------------------------------------------------------------
# 10k / 50k / 100k Multi-Tier Backtest, 30-Day Lock, Profit/Loss Audit (app_5.py)
# ----------------------------------------------------------------------------
def load_30d_pass_lock() -> Dict[str, Any]:
    if PASS_LOCK_30D_FILE.exists():
        try:
            data = json.loads(PASS_LOCK_30D_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {}


def merge_pass_tier_records(existing_recs: List[Dict[str, Any]], new_recs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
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
            "10000": {"capital": 10000.0, "cash": 10000.0, "total_bought": 0.0, "total_sold": 0.0, "total_profit": 0.0, "total_loss": 0.0, "positions": [], "closed": []},
            "50000": {"capital": 50000.0, "cash": 50000.0, "total_bought": 0.0, "total_sold": 0.0, "total_profit": 0.0, "total_loss": 0.0, "positions": [], "closed": []},
            "100000": {"capital": 100000.0, "cash": 100000.0, "total_bought": 0.0, "total_sold": 0.0, "total_profit": 0.0, "total_loss": 0.0, "positions": [], "closed": []},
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

    expected_cash = round(cap + realized_net - bought_from_pos, 2)
    tier["cash"] = max(0.0, expected_cash)
    tier["active_invested"] = round(bought_from_pos, 2)
    tier["cumulative_bought"] = round(bought_from_pos + bought_from_closed, 2)
    tier["total_bought"] = round(bought_from_pos, 2)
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
        sum(float(p.get("unrealized_pnl", 0.0)) for p in tier.get("positions", []) if float(p.get("unrealized_pnl", 0.0)) > 0), 2)
    unrealized_loss = round(
        sum(abs(float(p.get("unrealized_pnl", 0.0))) for p in tier.get("positions", []) if float(p.get("unrealized_pnl", 0.0)) < 0), 2)
    unrealized_pnl = round(unrealized_profit - unrealized_loss, 2)
    combined_profit = round(realized_profit + unrealized_profit, 2)
    combined_loss = round(realized_loss + unrealized_loss, 2)
    net_total_pnl = round(combined_profit - combined_loss, 2)
    open_market_val = round(
        sum(float(p.get("last_px", p.get("entry", 0.0))) * int(p.get("qty", 0)) for p in tier.get("positions", [])), 2)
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
        "paper_state": st.session_state.get("paper", {}),
        "my_trades": st.session_state.get("mine", {}),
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
        if "paper_state" in bundle and isinstance(bundle["paper_state"], dict) and bundle["paper_state"]:
            st.session_state.paper = bundle["paper_state"]
            save_state()
        if "my_trades" in bundle and isinstance(bundle["my_trades"], dict) and bundle["my_trades"]:
            st.session_state.mine = bundle["my_trades"]
            try:
                MY_FILE.write_text(json.dumps(st.session_state.mine, indent=1))
            except Exception:
                pass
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


@st.cache_data(ttl=3600, show_spinner=False)
def download_stock_matrices_23(start_date: str = "2008-01-01") -> List[tuple]:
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
            df_t = add_indicators(df_t, False)
            A = prep_strategy_data(df_t)
            n = len(df_t)
            entries = np.zeros((len(STRAT_NAMES), n), dtype=bool)
            stops = np.zeros((len(STRAT_NAMES), n), dtype=float)
            targets = np.zeros((len(STRAT_NAMES), n), dtype=float)
            for k in range(len(STRAT_NAMES)):
                S = compute_strategy(df_t, A, k)
                entries[k] = S["entry"]
                stops[k] = S["stop"]
                targets[k] = S["target"]
            out.append((tk, df_t, {"entries": entries, "stops": stops, "targets": targets}))
        except Exception:
            continue
    return out


def simulate_trade_legs(o: np.ndarray, h: np.ndarray, l: np.ndarray, c: np.ndarray,
                        entry_arr: np.ndarray, stop_arr: np.ndarray, target_arr: np.ndarray,
                        max_hold: int = 15) -> List[Tuple[float, float]]:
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
            fee_inr = calc_charges("BUY", ep * qty, "delivery") + calc_charges("SELL", xp * qty, "delivery")
            pnls.append(round(gross_inr - fee_inr, 2))
        else:
            scale = raw_qty
            gross_inr = (xp - ep) * scale
            fee_inr = (calc_charges("BUY", ep, "delivery") + calc_charges("SELL", xp, "delivery")) * scale
            pnls.append(round(gross_inr - fee_inr, 2))
    return pnls


def run_all_capital_tiers_fast(stock_matrices: List[tuple], max_combo_size: int = 2) -> Dict[float, pd.DataFrame]:
    combos = []
    for r in range(1, max_combo_size + 1):
        combos.extend(itertools.combinations(range(len(STRAT_NAMES)), r))
    prepared_stocks = [
        (tk, df_t["Open"].to_numpy(float), df_t["High"].to_numpy(float),
         df_t["Low"].to_numpy(float), df_t["Close"].to_numpy(float),
         mat["entries"], mat["stops"], mat["targets"])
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
                comb_stop, comb_target = stops[idx0], targets[idx0]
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

        combo_label = " + ".join(STRAT_NAMES[i] for i in combo)
        n_tr = len(combo_legs)
        for cap in CAPITAL_TIERS:
            if n_tr == 0:
                rows_by_cap[cap].append({
                    "Combo IDs": list(combo), "Capital": f"₹{int(cap):,}", "Size": c_len,
                    "Strategy / Combination": combo_label, "Trades": 0, "Win Rate %": 0.0,
                    "Profit Factor": 0.0, "Net P&L ₹": 0.0, "Return %": 0.0,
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
                "Combo IDs": list(combo), "Capital": f"₹{int(cap):,}", "Size": c_len,
                "Strategy / Combination": combo_label, "Trades": n_tr,
                "Win Rate %": round(win_rate, 1), "Profit Factor": round(pf, 2),
                "Net P&L ₹": round(net_pnl, 2), "Return %": round(ret_pct, 2),
            })
    return {cap: pd.DataFrame(rows_by_cap[cap]) for cap in CAPITAL_TIERS}


def apply_pass_fail_filter(raw_tables: Dict[float, pd.DataFrame], min_win_rate: float,
                           max_win_rate: float, min_trades: int) -> Dict[float, pd.DataFrame]:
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
        df_c = df_c.sort_values(["EOD Status", "Win Rate %", "Net P&L ₹"], ascending=[False, False, False]).reset_index(drop=True)
        filtered[cap] = df_c
    return filtered


def run_tier_auto_buy_sell_cycle(ledger: Dict[str, Any], stock_matrices: List[tuple],
                                 pass_tables: Dict[float, pd.DataFrame], rotate_underperforming: bool = True) -> List[str]:
    now_str = now_ist().strftime("%Y-%m-%d %H:%M:%S")
    actions: List[str] = []
    latest_bars: Dict[str, Dict[str, float]] = {}
    for tk, df_t, _ in stock_matrices:
        last_row = df_t.iloc[-1]
        latest_bars[tk] = {
            "open": float(last_row["Open"]), "high": float(last_row["High"]),
            "low": float(last_row["Low"]), "close": float(last_row["Close"]),
        }
    for cap_val in CAPITAL_TIERS:
        tier_key = str(int(cap_val))
        tier = normalize_tier_ledger(ledger["tiers"][tier_key], cap_val)
        tdf = pass_tables.get(cap_val, pd.DataFrame())
        passed_df = (
            tdf[tdf["EOD Status"].str.startswith("PASS")].sort_values(["Win Rate %", "Net P&L ₹"], ascending=[False, False])
            if (not tdf.empty and "EOD Status" in tdf.columns) else pd.DataFrame()
        )
        passed_names = set(passed_df["Strategy / Combination"].tolist()) if not passed_df.empty else set()
        kept_positions = []
        for pos in tier["positions"]:
            bar = latest_bars.get(pos["ticker"])
            if not bar:
                kept_positions.append(pos)
                continue
            exit_px, exit_reason = None, None
            if bar["low"] <= pos["stop"]:
                exit_px, exit_reason = min(bar["open"], pos["stop"]), "AUTO SELL (Stop-Loss)"
            elif bar["high"] >= pos["target"]:
                exit_px, exit_reason = max(bar["open"], pos["target"]), "AUTO SELL (Target Hit)"
            elif pos.get("bars_held", 0) >= 15:
                exit_px, exit_reason = bar["close"], "AUTO SELL (Time Exit)"
            elif rotate_underperforming and pos.get("strategy") and pos.get("strategy") not in passed_names:
                exit_px, exit_reason = bar["close"], "AUTO SELL (Strategy Rotated Out)"

            if exit_px is not None and exit_reason is not None:
                qty = int(pos["qty"])
                fees = calc_charges("BUY", float(pos["entry"]) * qty, "delivery") + calc_charges("SELL", float(exit_px) * qty, "delivery")
                net_pnl = round((float(exit_px) - float(pos["entry"])) * qty - fees, 2)
                tier["cash"] = round(float(tier["cash"]) + float(exit_px) * qty - fees, 2)
                if net_pnl >= 0:
                    tier["total_profit"] = round(float(tier.get("total_profit", 0.0)) + net_pnl, 2)
                else:
                    abs_loss = abs(net_pnl)
                    tier["total_loss"] = round(float(tier.get("total_loss", 0.0)) + abs_loss, 2)
                    record_passed_strategy_loss_entry(
                        tier_label=f"₹{int(cap_val):,}", strategy_name=str(pos.get("strategy", "Unknown")),
                        ticker=str(pos.get("ticker", "Unknown")), loss_rs=abs_loss,
                        loss_pct=(abs_loss / max(float(pos["entry"]) * qty, 1.0)) * 100.0, reason=exit_reason,
                    )
                tier["total_sold"] = round(float(tier.get("total_sold", 0.0)) + float(exit_px) * qty, 2)
                tier["closed"].append({**pos, "exit": round(float(exit_px), 2), "exit_time": now_str, "net_pnl": net_pnl, "reason": exit_reason})
                msg = f"[{tier_key}] {exit_reason}: {pos['ticker']} x{qty} @ ₹{exit_px:,.2f} | Net P&L ₹{net_pnl:+,.2f}"
                actions.append(msg)
                ledger["events"].insert(0, {"time": now_str, "tier": f"₹{int(cap_val):,}", "action": msg})
            else:
                cur_px = float(bar["close"])
                qty_now = int(pos.get("qty", 0))
                ent_px = float(pos.get("entry", cur_px))
                est_fee = (calc_charges("BUY", ent_px * qty_now, "delivery") + calc_charges("SELL", cur_px * qty_now, "delivery")) if qty_now > 0 else 0.0
                pos["last_px"] = round(cur_px, 2)
                pos["unrealized_pnl"] = round((cur_px - ent_px) * qty_now - est_fee, 2)
                pos["bars_held"] = int(pos.get("bars_held", 0)) + 1
                kept_positions.append(pos)
        tier["positions"] = kept_positions
        if passed_df.empty or float(tier["cash"]) <= 0:
            continue
        held_tickers = {p["ticker"] for p in tier["positions"]}
        used_strats = {p.get("strategy") for p in tier["positions"]}
        for _, cand_row in passed_df.iterrows():
            if float(tier["cash"]) < 10.0:
                break
            combo_ids = cand_row.get("Combo IDs", [])
            if not combo_ids:
                continue
            combo_name = cand_row["Strategy / Combination"]
            if combo_name in used_strats and len(passed_df) > 1:
                continue
            for tk, df_t, mat in stock_matrices:
                if float(tier["cash"]) < 10.0 or tk in held_tickers:
                    break
                if not all(bool(mat["entries"][idx][-1]) for idx in combo_ids):
                    continue
                ep = float(df_t["Close"].iloc[-1])
                st_p = float(max(mat["stops"][idx][-1] for idx in combo_ids))
                tg_p = float(min(mat["targets"][idx][-1] for idx in combo_ids))
                if not (np.isfinite(st_p) and np.isfinite(tg_p) and st_p < ep < tg_p):
                    continue
                alloc_budget = min(float(tier["cash"]), max(float(tier["cash"]) * 0.5, cap_val / 3.0))
                qty = int(alloc_budget // ep) or int(float(tier["cash"]) // ep)
                if qty < 1:
                    continue
                buy_cost = round(ep * qty, 2)
                tier["cash"] = round(float(tier["cash"]) - buy_cost, 2)
                tier["total_bought"] = round(float(tier.get("total_bought", 0.0)) + buy_cost, 2)
                tier["positions"].append({
                    "ticker": tk, "strategy": combo_name, "win_rate_pct": cand_row["Win Rate %"],
                    "qty": qty, "entry": round(ep, 2), "last_px": round(ep, 2), "unrealized_pnl": 0.0,
                    "stop": round(st_p, 2), "target": round(tg_p, 2), "entry_time": now_str, "bars_held": 0,
                })
                held_tickers.add(tk)
                used_strats.add(combo_name)
                msg = f"[{tier_key}] AUTO BUY: {tk} x{qty} @ ₹{ep:,.2f} | SL ₹{st_p:,.2f} | TGT ₹{tg_p:,.2f} | {combo_name}"
                actions.append(msg)
                ledger["events"].insert(0, {"time": now_str, "tier": f"₹{int(cap_val):,}", "action": msg})
    ledger["events"] = ledger["events"][:250]
    save_paper_ledger(ledger)
    return actions


@st.cache_data(ttl=300, show_spinner=False)
def fetch_5m_intraday_ist(ticker_sym: str) -> pd.DataFrame:
    try:
        df5 = yf.download(ticker_sym, period="2d", interval="5m", auto_adjust=True, progress=False)
        if df5 is not None and not df5.empty:
            if isinstance(df5.columns, pd.MultiIndex):
                df5.columns = df5.columns.get_level_values(0)
            return df5[["Open", "High", "Low", "Close", "Volume"]].dropna()
    except Exception:
        pass
    return pd.DataFrame()


def evaluate_live_orb_5m(ticker_sym: str, use_1h_sr: bool = True) -> Dict[str, Any]:
    df5 = fetch_5m_intraday_ist(ticker_sym)
    if df5.empty:
        return {"status": "NO_5M_DATA", "ticker": ticker_sym}
    idx_ist = df5.index.tz_localize(IST) if df5.index.tzinfo is None else df5.index.tz_convert(IST)
    df5_ist = df5.copy()
    df5_ist.index = idx_ist
    latest_date = df5_ist.index[-1].date()
    orb = extract_15m_orb_range_ist(df5_ist, latest_date)
    h1_zone = extract_1h_sr_zone_ist(df5_ist, latest_date) if use_1h_sr else None
    if orb is None:
        return {"status": "ORB_PENDING_0915_0930", "ticker": ticker_sym, "date": latest_date.isoformat(), "1h_sr": h1_zone}
    orb_hi, orb_lo = orb
    start_930 = dt.datetime.combine(latest_date, dt.time(9, 30), tzinfo=IST)
    post_df = df5_ist[df5_ist.index >= start_930]
    if post_df.empty:
        return {"status": "WAITING_POST_0930_5M_CLOSE", "ticker": ticker_sym, "orb_high": round(orb_hi, 2), "orb_low": round(orb_lo, 2)}
    c_arr, h_arr, l_arr = post_df["Close"].to_numpy(float), post_df["High"].to_numpy(float), post_df["Low"].to_numpy(float)
    last_close = float(c_arr[-1])
    last_ts = post_df.index[-1].strftime("%H:%M IST")
    if last_close > orb_hi:
        if is_fakeout_consolidating(c_arr, h_arr, l_arr, orb_hi, "LONG"):
            return {"status": "FAKEOUT_CONSOLIDATION_SKIPPED (BUY)", "ticker": ticker_sym, "orb_high": round(orb_hi, 2), "last_5m_close": round(last_close, 2), "time": last_ts}
        sl = max(orb_lo, (orb_hi + orb_lo) / 2.0)
        tgt = last_close + 2.0 * max(last_close - sl, 0.5)
        if h1_zone and last_close < h1_zone[1] < tgt:
            tgt = h1_zone[1]
        return {"status": "BUY_SIGNAL (5M CLOSE > 15M HIGH)", "ticker": ticker_sym, "entry": round(last_close, 2), "sl": round(sl, 2), "target": round(tgt, 2), "time": last_ts}
    if last_close < orb_lo:
        if is_fakeout_consolidating(c_arr, h_arr, l_arr, orb_lo, "SHORT"):
            return {"status": "FAKEOUT_CONSOLIDATION_SKIPPED (SELL)", "ticker": ticker_sym, "orb_low": round(orb_lo, 2), "last_5m_close": round(last_close, 2), "time": last_ts}
        sl = min(orb_hi, (orb_hi + orb_lo) / 2.0)
        tgt = last_close - 2.0 * max(sl - last_close, 0.5)
        if h1_zone and tgt < h1_zone[0] < last_close:
            tgt = h1_zone[0]
        return {"status": "SELL_SIGNAL (5M CLOSE < 15M LOW)", "ticker": ticker_sym, "entry": round(last_close, 2), "sl": round(sl, 2), "target": round(tgt, 2), "time": last_ts}
    return {"status": "INSIDE_15M_ORB_RANGE", "ticker": ticker_sym, "orb_high": round(orb_hi, 2), "orb_low": round(orb_lo, 2), "last_5m_close": round(last_close, 2), "time": last_ts}


# ----------------------------------------------------------------------------
# Helper functions from appold.py for Buy Stage & Tabs
# ----------------------------------------------------------------------------
def entry_block(qty: int, trade_mode: str | None = None):
    pst = st.session_state.paper
    check_intraday = (trade_mode == "Intraday") if trade_mode else is_intraday
    _, _, _, exp = paper_window()
    if exp:
        return "30-day paper window ended"
    if qty < 1:
        return "Quantity is 0"
    if len(pst["positions"]) >= max_pos:
        return f"Max open positions ({max_pos}) reached"
    if trades_today() >= max_trades_day:
        return f"Trades-per-day limit ({max_trades_day}) reached"
    if today_pnl() <= -pst["capital"] * loss_limit / 100:
        return "Daily loss limit reached"
    if check_intraday and not (market_open() and now_ist().time() < time(15, 0)):
        return "Intraday entries only 9:15–15:00 IST"
    return None


def auto_window(intraday: bool | None = None) -> bool:
    n = now_ist()
    use_intraday = is_intraday if intraday is None else intraday
    if use_intraday:
        return market_open() and time(9, 30) <= n.time() < time(14, 45)
    return n.weekday() < 5 and n.time() >= time(15, 15)


def split_candidates(df: pd.DataFrame, top: int, watch_n: int = 8, fee_override: float | None = None):
    pst = st.session_state.paper
    qty_fee_pct = fee_pct if fee_override is None else fee_override
    d = df.join(meta, on="Ticker")
    d = d[d["Price"].between(price_lo, price_hi)]
    if safe_only:
        d = d[(d["Board"] == "Main Board") & d["Series"].astype(str).isin(["EQ", "nan"]) & (d["Turnover"] >= 5e6)]
    buy = d[(d["N"] > 0) & (d["Exit"] != "EXIT")]
    if not buy.empty:
        q = np.minimum(trade_cap // buy["Price"], pst["cash"] // (buy["Price"] * (1 + qty_fee_pct / 100))).astype(int)
        buy = buy.assign(Qty=q)
        buy = buy[buy["Qty"] >= 1].sort_values("Score", ascending=False).head(top)
    w = d[(d["N"] == 0) & (d["Near"] != "") & (d["Price"] <= trade_cap)]
    return buy, w.sort_values("Score", ascending=False).head(watch_n)


def auto_paper_buy_secondary_mode():
    if not (auto_mode and auto_scan):
        return
    modes = [True, False] if is_both else [is_intraday]
    today_s = now_ist().date().isoformat()
    opened_by_mode = {"Intraday": [], "Swing": []}
    pst_s = st.session_state.paper

    for intraday_mode in modes:
        result = st_scan["results"].get(intraday_mode)
        if result is None or result["df"].empty:
            continue
        freshness_limit = 12 * 60 if intraday_mode else 90 * 60
        if (now_ist() - result["time"]).total_seconds() > freshness_limit or not auto_window(intraday_mode):
            continue
        mode_name = "Intraday" if intraday_mode else "Swing"
        product_name = "intraday" if intraday_mode else "delivery"
        mode_fee = round((calc_charges("BUY", trade_cap, product_name) +
                          calc_charges("SELL", trade_cap, product_name)) / (2 * trade_cap) * 100, 4)
        candidates, _ = split_candidates(result["df"], pick_n, fee_override=mode_fee)
        if candidates.empty:
            continue
        decisions = candidates.apply(
            lambda r: buy_decision(True, r["Chg %"], r["RSI"], r["Market"], r["Exit"],
                                   trade_economics(int(r["Qty"]), r["Price"], r["Target"], product_name),
                                   int(r["HistN"]), float(r["HistR"]), float(r.get("Ext", 0.0))), axis=1)
        candidates = candidates.assign(Decision=[x[0] for x in decisions])

        for candidate in candidates.sort_values("Score", ascending=False).itertuples():
            if sum(1 for x in pst_s["positions"] if x.get("auto")) >= auto_max_open:
                break
            if not candidate.Decision.startswith("✅"):
                continue
            if (any(x["ticker"] == candidate.Ticker for x in pst_s["positions"]) or
                    any(x["ticker"] == candidate.Ticker and x["time"][:10] == today_s for x in pst_s["closed"])):
                continue
            entry_px = float(candidate.Price)
            live_px = live_price(candidate.Ticker)
            if live_px is None or not np.isfinite(live_px) or live_px <= 0:
                continue
            max_chase_pct = 0.25 if intraday_mode else 0.75
            if abs(live_px / entry_px - 1.0) * 100 > max_chase_pct:
                continue
            entry_px = float(live_px)
            qty_s = int(min(trade_cap // entry_px, pst_s["cash"] // (entry_px * (1 + mode_fee / 100))))
            if qty_s < 1:
                continue
            if not valid_long_plan(entry_px, float(candidate.Stop), float(candidate.Target), intraday_mode):
                continue
            target_econ = trade_economics(qty_s, entry_px, float(candidate.Target), product_name)
            if target_econ["net"] < max(5.0, 2.0 * target_econ["charges"]):
                continue
            blocked = entry_block(qty_s, mode_name)
            if blocked:
                break
            open_position(candidate.Ticker, candidate.Symbol, entry_px, qty_s,
                          float(candidate.Stop), float(candidate.Target), strategy=candidate.Strategy,
                          why=candidate.Why, auto=True, trade_mode=mode_name,
                          rule_checks=candidate.RuleChecks, strategy_matches=int(candidate.N),
                          strategy_rule_sets=candidate.RuleSets)
            opened_by_mode[mode_name].append(candidate.Symbol)

    for mode_name, opened in opened_by_mode.items():
        if opened:
            st.caption(f"🤖 Automatic paper BUY ({mode_name}): " + ", ".join(opened))


@st.cache_data(ttl=900, max_entries=80, show_spinner=False)
def pick_figure(tk: str, k: int, intraday: bool, theme: str, bucket_: int):
    raw = get_ohlc(tk, "5d" if intraday else "1y", "5m" if intraday else "1d", bucket_)
    df = add_indicators(raw, intraday)
    A = prep_strategy_data(df)
    S = compute_strategy(df, A, k)
    L = strategy_last(df, A, S)
    n = 200 if intraday else 120
    plan = (dict(entry=float(df["Close"].iloc[-1]), stop=L["stop"], target=L["target"])
            if L["signal"] and np.isfinite(L["stop"]) else None)
    ov = build_overlays(df, A, S, [], sr_levels_now(df), k, plan=plan, view_n=n)
    return build_chart(df.iloc[-n:], ["EMA 20", "EMA 50"], None, ov, None, height=360), L


@st.cache_data(ttl=6 * 3600, max_entries=40, show_spinner=False)
def get_history(tk: str) -> pd.DataFrame:
    d = yf.download(tk, period="max", interval="1wk", auto_adjust=True, progress=False, threads=False)
    return flatten(d).dropna()


def daily_pnl(closed: list) -> pd.DataFrame:
    if not closed:
        return pd.DataFrame()
    d = pd.DataFrame(closed)
    d["Date"] = d["exit_time"].astype(str).str[:10]
    g = (d.groupby("Date").agg(Trades=("pnl", "size"), Wins=("pnl", lambda x: int((x > 0).sum())),
                               Losses=("pnl", lambda x: int((x <= 0).sum())), PnL=("pnl", "sum")).reset_index())
    g["Cumulative"] = g["PnL"].cumsum()
    return g


def daily_pnl_show(g: pd.DataFrame):
    show_table(g.iloc[::-1].rename(columns={"PnL": "Profit / loss ₹", "Cumulative": "Total so far ₹"}),
               {"Profit / loss ₹": "{:+,.2f}", "Total so far ₹": "{:+,.2f}"})


def daily_pnl_figure(g: pd.DataFrame) -> go.Figure:
    fig = go.Figure(go.Bar(x=g["Date"], y=g["PnL"], marker_color=["#16a34a" if v >= 0 else "#dc2626" for v in g["PnL"]],
                           text=[f"₹{v:+,.0f}" for v in g["PnL"]], textposition="outside"))
    fig.update_layout(height=260, template=T["plotly"], paper_bgcolor=T["bg"], plot_bgcolor=T["card"],
                      font=dict(color=T["fg"]), margin=dict(l=10, r=10, t=20, b=10), yaxis_title="₹")
    return fig


def paper_summary():
    pst = st.session_state.paper
    today = now_ist().date().isoformat()
    sold_today = sum(c["pnl"] for c in pst["closed"] if str(c["exit_time"])[:10] == today)
    total = sum(c["pnl"] for c in pst["closed"])
    open_pnl = sum(((live_price(p["ticker"]) or p["entry"]) - p["entry"]) * p["qty"] for p in pst["positions"])
    return sold_today, open_pnl, total


def bar_point(df, day, part):
    sub = df[pd.Series(df.index.date, index=df.index) == day]
    if sub.empty:
        sub = df.iloc[[-1]]
    if part == "Low":
        return sub["Low"].idxmin(), float(sub["Low"].min())
    if part == "High":
        return sub["High"].idxmax(), float(sub["High"].max())
    return sub.index[-1], float(sub["Close"].iloc[-1])


def load_lines() -> dict:
    try:
        return json.loads(LINES_FILE.read_text())
    except Exception:
        return {}


def save_lines():
    try:
        LINES_FILE.write_text(json.dumps(st.session_state.lines, indent=1))
    except Exception:
        pass


if "lines" not in st.session_state:
    st.session_state.lines = load_lines()


# ----------------------------------------------------------------------------
# Top Banners, Nifty State, 4-Metric Summary & Buy Stage (Exact appold.py UI)
# ----------------------------------------------------------------------------
for m_ in real_banners:
    note("error", m_)


@st.cache_data(ttl=900, show_spinner=False)
def nifty_state(b_: int):
    d = add_indicators(flatten(yf.download("^NSEI", period="1y", interval="1d", auto_adjust=True, progress=False,
                                           threads=False)).dropna(), False)
    return market_regime(d)["name"]


try:
    nifty_name = nifty_state(int(_time.time() // 900))
except Exception:
    nifty_name = "UNKNOWN"
_nk = {"UPTREND": "success", "SIDEWAYS": "warning", "DOWNTREND": "error"}.get(nifty_name, "info")
note(_nk, f"📊 **Nifty 50 (whole market) is in {nifty_name}.** "
          + ("Good: new buys are allowed." if nifty_name == "UPTREND" else
             "Careful: buy only strong setups, smaller size." if nifty_name == "SIDEWAYS" else
             "Most stocks fall when the market falls — new buys wait (switch off in ⚙️ More settings)."
             if nifty_name == "DOWNTREND" else "Could not read the Nifty trend."))

_cd = calc_charges("BUY", trade_cap, "delivery") + calc_charges("SELL", trade_cap, "delivery")
_ci = calc_charges("BUY", trade_cap, "intraday") + calc_charges("SELL", trade_cap, "intraday")
note("warning" if _cd / trade_cap > 0.01 else "info",
     f"💸 **Costs on a ₹{trade_cap:,} trade (INDmoney / INDstocks rates — editable in ⚙️ More settings):** "
     f"delivery (swing) ≈ ₹{_cd:,.2f} = {_cd / trade_cap * 100:.1f}% · intraday ≈ ₹{_ci:,.2f} = {_ci / trade_cap * 100:.1f}% "
     f"for buy + sell. The price must rise about that much before you earn anything. The DP fee "
     f"(₹{dp_fee:g} + 18% GST on every delivery sell) is fixed, so a bigger amount per trade hurts less. "
     f"Profit on shares held under 12 months is taxed at about {stcg_pct:g}% (short-term); intraday profit is taxed at your "
     f"slab rate. Profits shown in this app are after charges; “after tax” is an estimate, not tax advice.\n\n"
     f"செலவுகள்: வாங்க + விற்க ≈ ₹{_cd:,.2f}; இதை விட அதிகம் விலை உயர்ந்தால் தான் லாபம்.")

with st.expander("❓ Why 3:15 PM? How do I buy after 3:15 PM?"):
    st.markdown("""
**Why the app waits until 3:15 PM (swing):** a swing signal is based on the day's candle. Until the market closes at **3:30 PM** that candle can still change. At 3:15 PM the candle is almost final.
**How to buy in your INDmoney app:**
1. Between **3:15 and 3:30 PM**, place a **LIMIT** order near the buy zone (delivery / CNC for swing).
2. Right after the buy is filled, place the **stop-loss** (and a target) in the app.
""")

rt_, un_, tot_ = paper_summary()
y1_, y2_, y3_, y4_ = st.columns(4)
y1_.metric("Today's profit / loss (sold)", f"₹{rt_:+,.2f}")
y2_.metric("Open trades right now", f"₹{un_:+,.2f}")
y3_.metric("Total profit / loss", f"₹{tot_ + un_:+,.2f}")
y4_.metric("Wallet cash", f"₹{st.session_state.paper['cash']:,.0f}")

st.subheader(f"🎯 Buy stage — best first (top {pick_n}, {'Intraday' if is_intraday else 'Swing'}{' · both scanners active' if is_both else ''}, 23 strategies)")
if auto_mode:
    note("info", ("♾ **No limits:** it buys every ✅ setup, best first, until the wallet cash runs out. " if no_limits else
                  f"Multiple matching trades allowed; max {auto_max_open} automatic open trades and {max_trades_day} new trades/day. ") +
                 f"🤖 **AUTOMATIC mode — paper money only.** Spends about ₹{trade_cap:,} per trade (whole shares only), sets stop-loss and target itself, and sells at target / stop / trend break / time limit.")
else:
    st.caption("Manual mode: look at the Decision column, then press **Paper BUY** on the stock you like.")

if not auto_scan:
    note("info", "Auto-scan is OFF (⚙️ More settings → Auto picks).")
elif scan_res is None:
    done, tot = st_scan["progress"]
    note("info", f"Scanning {len(scan_tickers)} stocks with all {len(STRAT_NAMES)} strategies in the background… first list in 1–3 minutes ({done}/{tot}).")
else:
    age = int((now_ist() - scan_res["time"]).total_seconds() // 60)
    st.caption(f"Scanned {scan_res['n']} stocks at {scan_res['time']:%H:%M:%S} IST ({age} min ago) · updates every {scan_every} min while market is open")
    if scan_res["df"].empty:
        buy, watch = pd.DataFrame(), pd.DataFrame()
    else:
        buy, watch = split_candidates(scan_res["df"], pick_n)
    if not buy.empty:
        dd_ = buy.apply(lambda r: buy_decision(True, r["Chg %"], r["RSI"], r["Market"], r["Exit"],
                                            trade_economics(int(r["Qty"]), r["Price"], r["Target"], prod_now),
                                            int(r["HistN"]), float(r["HistR"]), float(r.get("Ext", 0.0))), axis=1)
        buy = buy.assign(Decision=[x[0] for x in dd_], DWhy=[x[1] for x in dd_])
        buy = (buy.assign(_w=buy["Decision"].str.startswith("⏳")).sort_values(["_w", "Score"], ascending=[True, False]).drop(columns="_w"))
    if buy.empty:
        note("wait", f"⚪ No safe BUY-stage stock right now (stocks above ₹{trade_cap:,} per share are skipped). NO TRADE is a valid decision.\n\nஇப்போது வாங்கும் பங்கு இல்லை. காத்திருக்கவும்.")
    else:
        for r in buy[buy["Decision"].str.startswith("✅")].head(3).itertuples():
            if market_open():
                alert(f"pick_{r.Ticker}_{now_ist().date()}_{int(is_intraday)}",
                      f"New buy setup: {r.Symbol} ({r.Strategy}) — stop ₹{r.Stop:,.2f}, target ₹{r.Target:,.2f}.",
                      f"புதிய வாங்கும் வாய்ப்பு: {r.Symbol} ({r.Strategy}) — ஸ்டாப் ₹{r.Stop:,.2f}, இலக்கு ₹{r.Target:,.2f}.")
        n_buy = int(buy["Decision"].str.startswith("✅").sum())
        note("success" if n_buy else "wait",
             f"🟢 **{n_buy} stock(s) you can BUY now** · {len(buy) - n_buy} at the right setup but WAIT. Best first (⭐).")
        held_t = {x["ticker"] for x in st.session_state.paper["positions"]}
        ranked = list(enumerate(buy.itertuples(), 1))
        best_i = next((i for i, r in ranked if not r.Decision.startswith("⏳")), None)

        def _status(i, r):
            if r.Ticker in held_t:
                return "✅ Holding"
            if r.Decision.startswith("⏳"):
                return f"Wait: {r.DWhy}"
            if auto_mode:
                q_status = int(min(trade_cap // r.Price, st.session_state.paper["cash"] // (r.Price * (1 + fee_pct / 100))))
                blocked_now = entry_block(q_status, "Intraday" if is_intraday else "Swing")
                if blocked_now:
                    return "⛔ " + blocked_now
                if not r.Decision.startswith("✅"):
                    return "⚠️ Not auto-buy: needs strong BUY"
                if i == best_i:
                    return "⭐ BEST — checking live quote + SL/target"
                return "Queued — risk/cash/position limits"
            return "Setup ready"

        rows_ = []
        for i, r in ranked:
            rows_.append({"#": i, "Stock": r.Symbol, "Decision": r.Decision, "🔵 Buy ₹": f"₹{r.Price:,.2f}",
                          "🔴 Stop-loss ₹": f"₹{r.Stop:,.2f} ({(r.Stop / r.Price - 1) * 100:.1f}%)",
                          "🟢 Target ₹": f"₹{r.Target:,.2f} ({(r.Target / r.Price - 1) * 100:+.1f}%)",
                          "Qty": r.Qty, "Invest ₹": r.Qty * r.Price, "Strategy": r.Strategy,
                          "Strategy rules": f"{int(r.CoreRulesPassed)}/{int(r.CoreRulesTotal)} passed",
                          "Status": _status(i, r)})
        show_table(pd.DataFrame(rows_), {"Invest ₹": "₹{:,.0f}"})

        st.markdown("**📈 Chart and details**")
        all_c = st.checkbox(f"Show chart + details for all {len(buy)} stocks", value=False, key="pick_all_charts")
        opts = [f"#{i} {r.Symbol} — {r.Decision}" for i, r in ranked]
        sel = st.selectbox("Choose a stock", opts)
        show_cards = ranked if all_c else [ranked[opts.index(sel)]]
        for i, r in show_cards:
            try:
                fig, Lp = pick_figure(r.Ticker, int(r.K), is_intraday, theme_name, bucket)
            except Exception:
                fig, Lp = None, None
            stop_, tgt_ = (Lp["stop"], Lp["target"]) if Lp and Lp["signal"] else (r.Stop, r.Target)
            econ_t = trade_economics(int(r.Qty), r.Price, tgt_, prod_now)
            loss_ = -trade_economics(int(r.Qty), r.Price, stop_, prod_now)["net"]
            gain_ = econ_t["net"]
            blk = entry_block(int(r.Qty)) or ("Already holding this stock in paper" if r.Ticker in held_t else None)
            cls = "g" if r.Decision.startswith("✅") else ("o" if r.Decision.startswith(("⚠️", "⏳")) else "r")
            with st.container(border=True):
                st.markdown(f'<span class="pill {cls}">#{i} {r.Decision}</span> **{r.Symbol}** · '
                            f'{_html.escape(str(r.Name)[:30])} — **₹{r.Price:,.2f}** · {r.Market}', unsafe_allow_html=True)
                st.markdown(f"**Why:** {r.Why}" + (f"\n\n**But:** {r.DWhy}" if r.Decision.startswith("⏳") else ""))
                plan_boxes(r.Price, r.Price * 0.997, r.Price * 1.002, stop_, tgt_)
                st.caption(f"Qty {r.Qty} ≈ ₹{r.Qty * r.Price:,.0f} · Max loss ₹{loss_:,.2f} · Net profit at target "
                           f"₹{gain_:,.2f} (≈ ₹{econ_t['after_tax']:,.2f} after tax · charges ₹{econ_t['charges']:,.2f}) · "
                           f"Selected strategy rules: {int(r.CoreRulesPassed)}/{int(r.CoreRulesTotal)} passed · "
                           f"Other strategies also matching: {r.Strategies}")
                with st.expander("📋 All matching strategies — exact BUY rules"):
                    saved_rule_sets = r.RuleSets or []
                    if saved_rule_sets:
                        for rule_set in saved_rule_sets:
                            st.markdown(f"**{rule_set.get('strategy', 'Strategy')}**")
                            for check in rule_set.get("checks", []):
                                st.write(("✅ " if check.get("passed") else "❌ ") + str(check.get("rule", "")))
                    else:
                        for lab, okk in r.RuleChecks:
                            st.write(("✅ " if okk else "❌ ") + lab)
                if fig is not None:
                    st.plotly_chart(fig, use_container_width=True, key=f"pickchart_{r.Ticker}")
                c1_, c2_ = st.columns(2)
                c1_.button("📈 Open in Stock tab", key=f"view_{r.Ticker}",
                           on_click=lambda t=r.Symbol: st.session_state.update(query=t))
                if c2_.button(f"Paper BUY × {r.Qty}", key=f"pbuy_{r.Ticker}", disabled=bool(blk)):
                    open_position(r.Ticker, r.Symbol, float(r.Price), int(r.Qty), float(stop_), float(tgt_),
                                  strategy=r.Strategy, why=r.Why, rule_checks=r.RuleChecks,
                                  strategy_matches=int(r.N), strategy_rule_sets=r.RuleSets)
                    st.rerun()
                if blk:
                    st.caption(f"⛔ Paper BUY unavailable: {blk}")
    auto_paper_buy_secondary_mode()
    if not watch.empty:
        st.markdown("**👀 Almost there — one condition missing** (❌ not yet)")
        show_table(watch[["Symbol", "Price", "Market", "Near", "Missing"]].rename(
            columns={"Near": "Strategy close to a signal", "Missing": "Still waiting for"}), {"Price": "₹{:,.2f}"})


# ----------------------------------------------------------------------------
# Tabs (appold.py 6 tabs + 2 new tabs for 10k/50k/100k Tiers & OTM/ATM/ITM)
# ----------------------------------------------------------------------------
tab_a, tab_s, tab_m, tab_p, tab_c, tab_tiers, tab_opt, tab_l = st.tabs([
    "📈 Stock",
    "🔍 Find stocks",
    "📌 My real trades",
    "🧾 Paper trades",
    "🧪 Compare strategies",
    "💰 10k / 50k / 100k Tiers & 30d Lock",
    "🎯 OTM / ATM / ITM Options",
    "🔔 Alerts",
])
sym = ticker.replace(".NS", "")

TFS = ["1 min", "3 min", "5 min", "15 min", "1 hour", "4 hour", "1 day"]
TF_SRC = {"1 min": ("5d", "1m", None), "3 min": ("5d", "1m", "3min"), "5 min": ("10d", "5m", None),
          "15 min": ("30d", "15m", None), "1 hour": ("3mo", "60m", None), "4 hour": ("1y", "60m", "4h"),
          "1 day": ("1y", "1d", None)}


@st.cache_data(ttl=300, max_entries=120, show_spinner=False)
def get_tf(tk: str, tf: str, bucket_: int) -> pd.DataFrame:
    per, itv, rule = TF_SRC[tf]
    dd = get_ohlc(tk, per, itv, bucket_)
    if dd is None or dd.empty:
        return pd.DataFrame()
    if rule:
        dd = dd.resample(rule, origin="start_day", offset="9h15min").agg(
            {"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"}).dropna(subset=["Close"])
    return dd


# ---- Tab 1: Stock Analysis (Exact appold.py + Strategy #22 & #23 + 15m ORB live check) ----
with tab_a:
    tf = st.selectbox("🕒 Chart timeframe", TFS, index=(2 if is_intraday else 6), key=f"tf_sel_{'i' if is_intraday else 's'}")
    tf_intra = tf != "1 day"
    mh_ = 20 if not tf_intra else 60
    try:
        raw = get_tf(ticker, tf, bucket)
    except Exception as ex:
        raw = pd.DataFrame()
        note("warning", f"Market data fetch failed: {ex}")
    if raw.empty or len(raw) < 60:
        note("warning", "Not enough candles for this symbol (need at least 60). Try another stock.")
    else:
        df = add_indicators(raw, tf_intra)
        ev = evaluate(df)
        price = ev["price"]
        A = prep_strategy_data(df)
        reg = market_regime(df)
        S_all = [compute_strategy(df, A, k) for k in range(len(STRAT_NAMES))]
        L_all = [strategy_last(df, A, S_) for S_ in S_all]
        try:
            S_sh = compute_short(df, tf_intra, A)
            Ls_all = [short_last(df, S_sh[k_]) for k_ in range(len(STRAT_NAMES))]
        except Exception:
            Ls_all = [dict(signal=False, missing=[], checks=[], stop=np.nan, target=np.nan, rr=np.nan) for _ in STRAT_NAMES]
        row = universe[universe["Ticker"] == ticker].iloc[0]
        pst = st.session_state.paper
        chg = (price / float(df["Close"].iloc[-2]) - 1) * 100
        zones = sr_levels_now(df)

        st.subheader(labels[ticker])
        t1_, t2_, t3_ = st.columns(3)
        t1_.metric("Latest close", f"₹{price:,.2f}", f"{chg:+.2f}% " + ("vs previous candle" if tf_intra else "today"))
        t2_.metric("Market", reg["name"])
        t3_.metric("Strategies saying (23)", f"{sum(x['signal'] for x in L_all)} BUY · {sum(x['signal'] for x in Ls_all)} SELL")
        if not price_lo <= price <= price_hi:
            note("info", f"Price ₹{price:,.2f} is outside your price filter ({pf_text}).")
        if row["Board"] == "SME":
            note("warning", "SME stock: usually needs a large minimum lot (often ₹1 lakh+ per order) and trades thinly.")

        strat = st.selectbox("Strategy (23 total)", STRAT_NAMES, key="strat_sel")
        k_sel = STRAT_NAMES.index(strat)
        S, L = S_all[k_sel], L_all[k_sel]
        Ls = Ls_all[k_sel]

        if k_sel == 22:
            orb_live_now = evaluate_live_orb_5m(ticker, use_1h_sr=True)
            note("info", f"⏱️ **#23 Live 15m ORB + 5m Close Check ({sym}):** {orb_live_now.get('status')} "
                         f"{'| Entry: ₹' + str(orb_live_now['entry']) + ' | SL: ₹' + str(orb_live_now['sl']) + ' | TGT: ₹' + str(orb_live_now['target']) if 'entry' in orb_live_now else ''}")

        stop, target = L["stop"], L["target"]
        have = bool(np.isfinite(stop))
        prod_ = "intraday" if is_intraday else "delivery"
        qty = max(0, int(min(trade_cap // price, pst["cash"] // (price * (1 + fee_pct / 100)))))
        econ_t = trade_economics(qty, price, target, prod_) if (have and qty) else None
        econ_s = trade_economics(qty, price, stop, prod_) if (have and qty) else None
        tr_hist = [x for x in simulate(df, S, cost_pct=0.2, max_hold=mh_) if not x["open"]]
        hist_r_ = float(np.mean([x["r"] for x in tr_hist])) if tr_hist else 0.0
        ext_ = (price - ev["ema20"]) / max(ev["atr"], 1e-9)
        dec, dwhy, dkind = buy_decision(L["signal"], chg, ev["rsi"], reg["name"], ev["exit_sig"], econ_t,
                                        len(tr_hist), hist_r_, ext_)
        can_buy = L["signal"] and dec.startswith(("✅", "⚠️"))
        if can_buy:
            note(dkind, f"**{dec}** — {strat}\n{L['reason']}\n\nவாங்கலாம்: காரணம் மேலே; ஸ்டாப்-லாஸ் மற்றும் இலக்கு கீழே.")
            alert(f"strat_{ticker}_{k_sel}_{df.index[-1]}",
                  f"BUY signal ({strat}): {sym} — stop ₹{stop:,.2f}, target ₹{target:,.2f}.",
                  f"வாங்கும் சிக்னல் ({strat}): {sym} — ஸ்டாப் ₹{stop:,.2f}, இலக்கு ₹{target:,.2f}.")
        elif L["signal"]:
            note(dkind, f"**{dec}** — {dwhy}. The {strat} setup is there, but the timing is not good.")
        elif dec.startswith("❌"):
            note("error", f"**{dec}** — {dwhy}.\n\nவாங்க வேண்டாம்.")
        else:
            note("wait", f"**{dec}** — {strat}: still missing — " + "; ".join(L["missing"][:2]) + "\n\nகாத்திருக்கவும்.")

        if Ls["signal"]:
            note("error", f"🔻 **SELL setup (short) — {strat}:** sell near ₹{price:,.2f} · stop-loss ₹{Ls['stop']:,.2f} · "
                          f"target ₹{Ls['target']:,.2f} (R:R 1:{Ls['rr']:.1f}).")

        loss_stop = -econ_s["net"] if econ_s else np.nan
        gain_tgt = econ_t["gross"] if econ_t else np.nan
        charges = econ_t["charges"] if econ_t else np.nan
        plan = dict(entry=price, stop=stop, target=target) if (L["signal"] and have) else None
        if plan:
            plan_boxes(price, price * 0.997, price * 1.002, stop, target)
            st.caption(f"Qty {qty} ≈ ₹{price * qty:,.0f} · Max loss ₹{loss_stop:,.2f} · Net profit at target ₹{gain_tgt - charges:,.2f}")

        g1_, g2_, g3_, g4_ = st.columns(4)
        show_sr = g1_.checkbox("Support / resistance", value=False, key="tg_sr")
        show_hist = g2_.checkbox("Past buys & sells", value=False, key="tg_hist")
        show_warn = g3_.checkbox("Warnings", value=False, key="tg_warn")
        show_struct = g4_.checkbox("BOS / CHoCH", value=False, key="tg_struct")
        if simple:
            show = ["EMA 20", "EMA 50"]
        else:
            show = st.multiselect("Indicators", ["EMA 20", "EMA 50", "EMA 200", "Supertrend", "Bollinger", "VWAP", "Volume", "RSI", "MACD", "CCI"],
                                  default=["EMA 20", "EMA 50", "Volume", "RSI", "MACD"])
        view_n = 240 if tf_intra else 120
        sp_ = dict(stop=Ls["stop"], target=Ls["target"]) if Ls["signal"] else None
        ov = build_overlays(df, A, S, simulate(df, S, max_hold=mh_), zones, k_sel, show_sr, show_hist, show_warn, plan, view_n,
                            sp_, show_struct)
        levels = []
        for h_ in st.session_state.mine["open"]:
            if h_["ticker"] == ticker:
                _, tr2_, _, _ = my_eval(h_, price)
                levels += [("My buy", h_["entry"], "#a855f7"), ("My stop", tr2_, "#f97316")]
        my_lines = st.session_state.lines.get(ticker, [])
        st.plotly_chart(build_chart(df.iloc[-view_n:], show, levels or None, ov, my_lines), use_container_width=True)

        t_pnl = today_pnl()
        _, _, _, expired = paper_window()
        override = st.checkbox("Allow a paper trade without a BUY decision (not recommended)", key="override")
        blocked = None
        if expired:
            blocked = "30-day paper window has ended. Reset it in the Paper trades tab."
        elif not (can_buy or override):
            blocked = f"Decision is {dec} — discipline: skip."
        elif qty < 1:
            blocked = f"Quantity is 0 (amount ₹{trade_cap:,}, wallet cash ₹{pst['cash']:,.0f})."
        elif len(pst["positions"]) >= max_pos:
            blocked = f"Max open positions ({max_pos}) reached."
        elif trades_today() >= max_trades_day:
            blocked = f"Trades-per-day limit ({max_trades_day}) reached."
        elif t_pnl <= -pst["capital"] * loss_limit / 100:
            blocked = "Daily loss limit reached."
        elif is_intraday and not (market_open() and now_ist().time() < time(15, 0)):
            blocked = "Intraday entries only between 9:15 and 15:00 IST on trading days."
        if blocked:
            st.caption(f"⛔ Paper BUY unavailable: {blocked}")
        if st.button(f"Paper BUY {sym} × {qty} @ ₹{price:,.2f}", disabled=bool(blocked)):
            stop_use = stop if have else price - max(1.5 * ev["atr"], price * 0.01)
            tgt_use = target if have else price + 2 * (price - stop_use)
            open_position(ticker, sym, price, qty, stop_use, tgt_use, strategy=strat,
                          why=L["reason"] or "Manual (no signal)", rule_checks=L["checks"],
                          strategy_matches=sum(1 for x in L_all if x["signal"]),
                          strategy_rule_sets=pack_last_rule_sets(L_all))
            st.rerun()

        with st.expander("✅ Rule-by-rule: why this decision"):
            for lab, okk in L["checks"]:
                st.write(("✅ " if okk else "❌ ") + lab)
        rows_ = [{"Strategy": nm, "Signal": "BUY WATCH" if x["signal"] else ("SELL SETUP" if y_["signal"] else "WAIT / NO TRADE"),
                  "Stop": x["stop"] if x["signal"] else np.nan, "Target": x["target"] if x["signal"] else np.nan,
                  "Why / what is missing": (x["reason"][:110] if x["signal"] else
                                            "Missing: " + (x["missing"][0] if x["missing"] else "—"))}
                 for nm, x, y_ in zip(STRAT_NAMES, L_all, Ls_all)]
        with st.expander(f"📋 All {len(STRAT_NAMES)} strategies + their exact rules"):
            show_table(pd.DataFrame(rows_), {"Stop": "₹{:,.2f}", "Target": "₹{:,.2f}"})


# ---- Tab 2: Find Stocks (Exact appold.py) ----
with tab_s:
    st.write(f"Auto-scan watches **{len(scan_tickers)}** stocks ({mode}) across all **{len(STRAT_NAMES)}** strategies — price filter ({pf_text}) applied.")
    st.button("🔄 Scan now", on_click=st_scan["event"].set)
    if scan_res is None:
        note("info", "First scan is running in the background…")
    elif scan_res["df"].empty:
        note("warning", "No usable data returned. Yahoo may be throttling — it will retry automatically.")
    else:
        res = scan_res["df"].join(meta, on="Ticker")
        res = res[res["Price"].between(price_lo, price_hi)]
        only = st.checkbox("Show BUY WATCH only", value=True)
        if only:
            res = res[res["Signal"] == "BUY WATCH"]
        res = res.assign(_b=(res["Signal"] != "BUY WATCH")).sort_values(["_b", "Score"], ascending=[True, False])
        st.caption(f"{len(res)} rows · scanned {scan_res['n']} · {scan_res['time']:%H:%M:%S} IST")
        scan_cols = (["Symbol", "Price", "Stop", "Target", "Strategy", "Signal"] if simple else
                     ["Symbol", "Name", "Board", "Price", "Stop", "Target", "N", "Strategies", "Market", "Chg %", "RSI",
                      "Vol ×avg", "Signal", "Exit", "Score", "Near", "Missing"])
        show_table(res[scan_cols], {"Price": "₹{:,.2f}", "Stop": "₹{:,.2f}", "Target": "₹{:,.2f}", "Chg %": "{:.2f}",
                                    "RSI": "{:.1f}", "Vol ×avg": "{:.2f}", "Score": "{:.2f}"})


# ---- Tab 3: My Real Trades (Exact appold.py) ----
with tab_m:
    mine = st.session_state.mine
    note("info", "Mark the price you REALLY bought at. The app draws it on the chart, tracks the live price, moves a "
                 "trailing stop up as profit grows, and warns you (Tamil + English) when the price falls.")
    with st.expander(f"➕ Add a trade I bought: {sym}", expanded=not mine["open"]):
        lp = live_price(ticker) or 0.0
        m1, m2 = st.columns(2)
        buy_px = m1.number_input("My buy price (₹)", 0.0, 1000000.0, float(round(lp, 2)), 0.05, key=f"mybuy_{ticker}")
        qty_in = m2.number_input("Quantity", 1, 1000000, 1, 1, key=f"myqty_{ticker}")
        stop_pct = st.number_input("Stop-loss % below buy price", 0.3, 10.0, 1.0, 0.1, key=f"mystop_{ticker}")
        rr_in = st.selectbox("Target (reward : risk)", [1.5, 2.0, 3.0], index=1, key="myrr")
        why_in = st.text_input("Why did I buy? (optional)", key=f"mywhy_{ticker}")
        if st.button("Add to my trades", key="myadd"):
            if buy_px <= 0:
                note("error", "Enter your buy price.")
            else:
                stop_ = buy_px * (1 - stop_pct / 100)
                mine["open"].append({"id": mine["next_id"], "ticker": ticker, "symbol": sym,
                                     "mode": "Intraday" if is_intraday else "Swing", "entry": round(buy_px, 2),
                                     "qty": int(qty_in), "stop": round(stop_, 2),
                                     "target": round(buy_px + (buy_px - stop_) * rr_in, 2), "peak": round(buy_px, 2), "note": why_in,
                                     "time": now_ist().isoformat(timespec="seconds")})
                mine["next_id"] += 1
                save_mine()
                st.rerun()

    st.subheader("My open trades")
    if not mine["open"]:
        st.caption("No open trades.")
    for h in list(mine["open"]):
        px = live_price(h["ticker"]) or h["entry"]
        e, _ = position_signal(h)
        state, trail, peak, sd = my_eval(h, px, e)
        pnl, pct = (px - h["entry"]) * h["qty"], (px / h["entry"] - 1) * 100
        with st.container(border=True):
            st.markdown(f"**{h['symbol']}** × {h['qty']} · my buy **₹{h['entry']:,.2f}** · now **₹{px:,.2f}** ({pct:+.2f}%) · P&L **₹{pnl:+,.2f}**")
            if st.button("✅ I sold it", key=f"mysold_{h['id']}"):
                mine["open"] = [x for x in mine["open"] if x["id"] != h["id"]]
                mine["closed"].append({**h, "exit": round(px, 2), "pnl": round(pnl, 2), "exit_time": now_ist().isoformat(timespec="seconds")})
                save_mine()
                st.rerun()


# ---- Tab 4: Paper Trades (Exact appold.py) ----
with tab_p:
    s = st.session_state.paper
    start, end, day_no, expired = paper_window()
    marks = {p["id"]: (live_price(p["ticker"]) or p["entry"]) for p in s["positions"]}
    equity = s["cash"] + sum(p["qty"] * marks[p["id"]] for p in s["positions"])
    pnl_total = equity - s["capital"]
    closed = pd.DataFrame(s["closed"])
    wins = int((closed["pnl"] > 0).sum()) if not closed.empty else 0
    m1, m2, m3, m4, m5 = st.columns(5)
    m1.metric("Start capital", f"₹{s['capital']:,.0f}")
    m2.metric("Cash", f"₹{s['cash']:,.2f}")
    m3.metric("Equity", f"₹{equity:,.2f}", f"{pnl_total:+,.2f}")
    m4.metric("Day", f"{day_no} / {PAPER_DAYS}" if not expired else "Complete")
    m5.metric("Overall win rate", f"{wins / len(closed) * 100:.0f}%" if len(closed) else "—")

    if st.button("➕ Add ₹5,000 to paper wallet"):
        s["cash"] += 5000
        s["capital"] += 5000
        save_state()
        st.rerun()

    st.subheader("Open positions")
    if not s["positions"]:
        st.caption("No open positions.")
    for p in list(s["positions"]):
        px = marks[p["id"]]
        u = (px - p["entry"]) * p["qty"]
        cols = st.columns([2, 1, 1, 1, 1, 1])
        cols[0].write(f"**{p['symbol']}** ({p['mode']}) — {p.get('strategy', '')}")
        cols[1].write(f"Qty {p['qty']}")
        cols[2].write(f"In ₹{p['entry']:,.2f}")
        cols[3].write(f"Now ₹{px:,.2f}")
        cols[4].write(f"P&L {u:+,.2f}")
        if cols[5].button("Close", key=f"close_{p['id']}"):
            close_position(p, px, "Manual close")
            st.rerun()

    st.subheader("Closed trades — Strategy-wise review")
    if closed.empty:
        st.caption("No closed trades yet.")
    else:
        view = closed.reindex(columns=["symbol", "strategy", "mode", "qty", "entry", "exit", "pnl", "reason", "time", "exit_time"]).fillna({"strategy": "—"})
        show_table(view.iloc[::-1], {"entry": "₹{:,.2f}", "exit": "₹{:,.2f}", "pnl": "{:+,.2f}"})


# ---- Tab 5: Compare Strategies (Exact appold.py across all 23 strategies) ----
LIQUID = ["RELIANCE", "TCS", "HDFCBANK", "INFY", "ICICIBANK", "SBIN", "ITC", "LT", "BHARTIARTL", "AXISBANK",
          "KOTAKBANK", "HINDUNILVR", "BAJFINANCE", "MARUTI", "SUNPHARMA", "TATASTEEL", "NTPC", "POWERGRID", "ONGC",
          "COALINDIA", "WIPRO", "HCLTECH", "ASIANPAINT", "ADANIPORTS", "TITAN", "ULTRACEMCO", "JSWSTEEL", "TECHM",
          "BPCL", "IOC", "HINDALCO", "GRASIM"]


@st.cache_data(ttl=3600, show_spinner=False)
def get_basket(tickers: tuple, per: str) -> dict:
    raw = yf.download(list(tickers), period=per, interval="1d", auto_adjust=True, progress=False, threads=True, group_by="ticker")
    out = {}
    for t in tickers:
        d = extract(raw, t)
        if d is not None:
            d = d.dropna(subset=["Close"])
            if len(d) > 200:
                out[t] = d
    return out


def run_compare(data: dict) -> dict:
    cost = 2 * fee_pct + 0.10
    used = {t: d for t, d in data.items() if price_lo <= float(d["Close"].iloc[-1]) <= price_hi}
    res, bh = {k: [] for k in range(len(STRAT_ALL))}, []
    for t, d0 in used.items():
        d = add_indicators(d0.copy(), False)
        if len(d) < 200:
            continue
        A = prep_strategy_data(d)
        bh.append((d["Close"].iloc[-1] / d["Close"].iloc[0] - 1) * 100)
        for k in range(len(STRAT_ALL)):
            res[k] += [x for x in simulate(d, compute_strategy(d, A, k), cost_pct=cost) if not x["open"]]
    rows = []
    for k, nm in enumerate(STRAT_ALL):
        tr = res[k]
        if not tr:
            rows.append({"Strategy": nm, "Trades": 0})
            continue
        r, pc = np.array([x["r"] for x in tr]), np.array([x["ret"] for x in tr])
        gw, gl = pc[pc > 0].sum(), -pc[pc < 0].sum()
        rows.append({"Strategy": nm, "Trades": len(tr), "Win %": (pc > 0).mean() * 100, "Avg R": r.mean(),
                     "Avg % / trade": pc.mean(), "Profit factor": gw / gl if gl > 0 else np.nan,
                     "Sum of returns %": pc.sum(), "Worst trade %": pc.min(),
                     "Avg days held": np.mean([x["exit_idx"] - x["entry_idx"] for x in tr])})
    return {"rows": pd.DataFrame(rows), "stocks": len(bh), "cost": cost,
            "bh_avg": float(np.mean(bh)) if bh else np.nan,
            "bh_pos": float((np.array(bh) > 0).mean() * 100) if bh else np.nan}


with tab_c:
    st.button("▶ Compare all 23 strategies", on_click=lambda: st.session_state.update(do_scan=True))
    if st.session_state.do_scan:
        with st.spinner("Downloading 3 years of data and testing all 23 strategies…"):
            try:
                st.session_state.cmp = run_compare(get_basket(tuple(f"{x}.NS" for x in LIQUID), "3y"))
            except Exception as ex:
                st.session_state.cmp = {"error": str(ex)}
        st.session_state.do_scan = False
        st.rerun()
    cmp_ = st.session_state.get("cmp")
    if cmp_ is None:
        note("info", "Press **Compare all 23 strategies** to see 3-year historical results.")
    elif "error" in cmp_:
        note("error", f"Comparison failed: {cmp_['error']}")
    else:
        show_table(cmp_["rows"], {"Win %": "{:.0f}", "Avg R": "{:+.2f}", "Avg % / trade": "{:+.2f}", "Profit factor": "{:.2f}",
                                  "Sum of returns %": "{:+.1f}", "Worst trade %": "{:.1f}", "Avg days held": "{:.1f}"})


# ---- Tab 6: 10k / 50k / 100k Multi-Tier Backtest, 30-Day Lock, Profit/Loss Audit (from app_5.py) ----
with tab_tiers:
    st.subheader("💰 2008–Now Multi-Tier Strategy Filter & Auto Buy/Sell (₹10k / ₹50k / ₹100k)")
    if "ledger" not in st.session_state:
        st.session_state.ledger = load_paper_ledger()

    tc1, tc2, tc3 = st.columns([1.2, 1, 1])
    max_sz = tc1.selectbox("Max Strategy Combinations", [1, 2], index=1,
                           format_func=lambda x: {1: "Singles (23)", 2: "Singles + Pairs (276)"}[x])
    min_trades = tc2.number_input("Min Historical Trades", 1, 200, 8, 1)
    rotate_strat = tc3.checkbox("🔄 Auto-Rotate Failing Strategy", value=True)

    tb1, tb2, tb3 = st.columns(3)
    run_bt_btn = tb1.button("🚀 Run 2008+ Tier Backtest", type="primary", use_container_width=True)
    run_auto_btn = tb2.button("⚡ Execute Tier Auto Buy/Sell Now", use_container_width=True)
    save_eod_btn = tb3.button("🔒 Lock/Save 30d & EOD Pass", use_container_width=True)

    with st.spinner("Loading 2008–today NSE matrices across 23 strategies..."):
        stock_matrices = download_stock_matrices_23(start_date=bt_start_date)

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

    if run_bt_btn or ("raw_cap_tables" not in st.session_state) or (st.session_state.get("raw_bt_key") != (bt_start_date, max_sz)):
        with st.spinner("⚡ Running 1-Pass Backtest across ₹10k, ₹50k & ₹100k..."):
            st.session_state.raw_cap_tables = run_all_capital_tiers_fast(stock_matrices=stock_matrices, max_combo_size=max_sz)
            st.session_state.raw_bt_key = (bt_start_date, max_sz)

    cap_tables = apply_pass_fail_filter(st.session_state.raw_cap_tables, win_min, win_max, int(min_trades))

    if has_active_30d_lock and has_nonempty_locked_tiers:
        name_to_idx = {nm: idx for idx, nm in enumerate(STRAT_NAMES)}
        for cap in CAPITAL_TIERS:
            recs = tiers_dict.get(str(int(cap)), [])
            if not recs:
                continue
            cur_df = cap_tables.get(cap, pd.DataFrame())
            existing_pass_names = (
                set(cur_df[cur_df["EOD Status"].str.startswith("PASS")]["Strategy / Combination"].tolist())
                if (not cur_df.empty and "EOD Status" in cur_df.columns) else set()
            )
            extra_rows = []
            for r in recs:
                cname_saved = r.get("Strategy / Combination", "")
                if cname_saved and cname_saved not in existing_pass_names:
                    mapped_ids = [name_to_idx[part.strip()] for part in cname_saved.split("+") if part.strip() in name_to_idx] or [11]
                    extra_rows.append({
                        "Combo IDs": mapped_ids, "Capital": f"₹{int(cap):,}", "Size": len(mapped_ids),
                        "Strategy / Combination": cname_saved, "Trades": int(min_trades),
                        "Win Rate %": r.get("Win Rate %", 50.0), "Profit Factor": 1.5,
                        "Net P&L ₹": r.get("Net P&L ₹", 0.0), "Return %": r.get("Return %", 0.0),
                        "EOD Status": "PASS ✅",
                    })
            if extra_rows:
                cap_tables[cap] = pd.concat([pd.DataFrame(extra_rows), cur_df], ignore_index=True)

    if run_bt_btn or not has_nonempty_locked_tiers:
        tier_str_map = {
            str(int(cap)): cap_tables[cap][cap_tables[cap]["EOD Status"].str.startswith("PASS")][
                ["Strategy / Combination", "Win Rate %", "Net P&L ₹", "Return %"]
            ].to_dict("records")
            for cap in CAPITAL_TIERS if cap in cap_tables and not cap_tables[cap].empty and "EOD Status" in cap_tables[cap].columns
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
        note("info", f"🗓️ **30-Day Lock Active (No Reset on Update):** Started {lock_state.get('cycle_started_at', 'N/A')} · "
                     f"Active Until {lock_state.get('locked_until_str', 'N/A')} (**{rem_days} days remaining**)")

    if auto_mode or run_auto_btn:
        recent_actions = run_tier_auto_buy_sell_cycle(st.session_state.ledger, stock_matrices, cap_tables, rotate_strat)
        for act in recent_actions[:5]:
            st.toast(act, icon="🤖")

    agg_cash = agg_active = agg_profit = agg_loss = 0.0
    for cap_v in CAPITAL_TIERS:
        acc_v = summarize_tier_accounts(normalize_tier_ledger(st.session_state.ledger["tiers"][str(int(cap_v))], cap_v))
        agg_cash += acc_v["cash"]
        agg_active += acc_v["active_invested"]
        agg_profit += acc_v["total_profit"]
        agg_loss += acc_v["total_loss"]

    ov1, ov2, ov3, ov4, ov5 = st.columns(5)
    ov1.metric("💵 Total Cash Left", f"₹{agg_cash:,.2f}")
    ov2.metric("🛒 Active Invested", f"₹{agg_active:,.2f}")
    ov3.metric("📈 Total Profit", f"₹{agg_profit:,.2f}")
    ov4.metric("📉 Total Loss", f"₹{agg_loss:,.2f}")
    ov5.metric("💼 Total Portfolio Value", f"₹{(agg_cash + agg_active + agg_profit - agg_loss):,.2f}")

    sub_tabs = st.tabs(["💰 ₹10,000", "💰 ₹50,000", "💰 ₹1,00,000", "🤖 Tier Auto Ledger", "🏆 Profit Combos & ⚠️ Losses"])
    next_day_ready: Dict[str, List[str]] = {}
    for idx_t, cap_val in enumerate(CAPITAL_TIERS):
        with sub_tabs[idx_t]:
            tdf = cap_tables.get(cap_val, pd.DataFrame())
            passed_df = tdf[tdf["EOD Status"].str.startswith("PASS")].drop(columns=["Combo IDs"], errors="ignore") if not tdf.empty else pd.DataFrame()
            failed_df = tdf[~tdf["EOD Status"].str.startswith("PASS")].drop(columns=["Combo IDs"], errors="ignore") if not tdf.empty else pd.DataFrame()
            short_key = f"{int(cap_val // 1000)}k"
            next_day_ready[short_key] = passed_df["Strategy / Combination"].tolist() if not passed_df.empty else []

            if not passed_df.empty:
                sync_profitable_combinations(passed_df.to_dict("records"), f"₹{int(cap_val):,}")

            c_m1, c_m2, c_m3 = st.columns(3)
            c_m1.metric("PASS ✅ Combos", len(passed_df))
            c_m2.metric("FAIL ❌ Combos", len(failed_df))
            c_m3.metric("Top Win Rate", f"{passed_df['Win Rate %'].max():.1f}%" if not passed_df.empty else "0.0%")

            st.markdown(f"**✅ {short_key}_passed_combinations (Eligible for Live / Next Day Auto-Trade)**")
            if passed_df.empty:
                note("warning", f"No combination passed {win_min:.0f}%–{win_max:.0f}% win rate for ₹{int(cap_val):,}.")
            else:
                show_table(passed_df, {"Net P&L ₹": "{:+,.2f}", "Return %": "{:+.2f}%", "Win Rate %": "{:.1f}%"})
            with st.expander(f"📋 View All FAIL ❌ Combinations ({len(failed_df)})"):
                show_table(failed_df.head(50), {"Net P&L ₹": "{:+,.2f}", "Return %": "{:+.2f}%", "Win Rate %": "{:.1f}%"})

    with sub_tabs[3]:
        for cap_val in CAPITAL_TIERS:
            tk_str = str(int(cap_val))
            tier_obj = normalize_tier_ledger(st.session_state.ledger["tiers"][tk_str], cap_val)
            acc = summarize_tier_accounts(tier_obj)
            st.markdown(f"**Tier ₹{int(cap_val):,} Account Summary**")
            a1, a2, a3, a4, a5 = st.columns(5)
            a1.metric("Cash Left", f"₹{acc['cash']:,.2f}")
            a2.metric("Active Bought", f"₹{acc['active_invested']:,.2f}")
            a3.metric("Total Profit", f"₹{acc['total_profit']:,.2f}")
            a4.metric("Total Loss", f"₹{acc['total_loss']:,.2f}")
            a5.metric("Net P&L", f"₹{acc['net_total_pnl']:+,.2f}")
            if tier_obj["positions"]:
                show_table(pd.DataFrame(tier_obj["positions"]))
            if tier_obj["closed"]:
                with st.expander(f"Closed Trades ({len(tier_obj['closed'])}) — ₹{int(cap_val):,}"):
                    show_table(pd.DataFrame(tier_obj["closed"]).iloc[::-1])

        st.divider()
        st.markdown("**💾 Backup & Restore Previous Money / Profit / Loss / 30-Day Lock State**")
        bk1, bk2 = st.columns(2)
        with bk1:
            st.download_button(
                label="⬇️ Download Full Backup JSON",
                data=export_all_persistent_state(),
                file_name=f"trading_backup_{dt.datetime.now(IST).strftime('%Y%m%d_%H%M')}.json",
                mime="application/json",
                use_container_width=True,
            )
        with bk2:
            uploaded_bk = st.file_uploader("Upload Backup JSON to Restore", type=["json"], key="restore_bk_json")
            if uploaded_bk is not None and st.button("♻️ Restore Uploaded Backup", use_container_width=True):
                ok_r, msg_r = import_all_persistent_state(uploaded_bk.read().decode("utf-8"))
                if ok_r:
                    st.session_state.ledger = load_paper_ledger()
                    note("success", msg_r)
                    st.rerun()
                else:
                    note("error", msg_r)

    with sub_tabs[4]:
        st.markdown("**🏆 Profitable Combinations (Highest Profit First)**")
        prof_list = load_profitable_combinations()
        if prof_list:
            show_table(pd.DataFrame(prof_list).rename(columns={
                "updated_at": "Updated", "tier": "Capital Tier", "combination": "Combination",
                "profit_count": "Profit Count", "profit_pct": "Profit %", "profit_rs": "Profit ₹",
                "win_rate_pct": "Win Rate %",
            }), {"Profit ₹": "₹{:,.2f}", "Profit %": "{:+.2f}%", "Win Rate %": "{:.1f}%"})
        else:
            st.caption("No profitable combinations recorded yet.")

        st.divider()
        st.markdown("**⚠️ Loss List — Passed Strategies That Incurred Losses (Review: Remove or Keep)**")
        loss_list = load_passed_strategy_losses()
        if loss_list:
            show_table(pd.DataFrame(loss_list).rename(columns={
                "time": "Time", "tier": "Tier", "strategy": "Passed Strategy",
                "ticker": "Stock", "loss_rs": "Loss ₹", "loss_pct": "Loss %",
                "reason": "Exit Reason", "action": "Action",
            }), {"Loss ₹": "₹{:,.2f}", "Loss %": "{:.2f}%"})
        else:
            note("success", "Zero losses recorded from passed strategies.")

    if save_eod_btn:
        save_passed_combinations_by_heading(next_day_ready, win_min, win_max, bt_start_date)
        note("success", "Saved & Locked PASS combinations into 30-day lock and passed_combinations_by_capital.json!")


# ---- Tab 7: OTM / ATM / ITM Options Engine & Daily EOD (from app_5.py / appOTMATMITM.py) ----
with tab_opt:
    st.subheader("🎯 OTM / ATM / ITM Options Engine & Daily EOD Log")
    if "opt_state" not in st.session_state:
        st.session_state.opt_state = opt_mod.load_state()
    opt_state = st.session_state.opt_state
    opt_cfg = opt_state.setdefault("config", {})

    oc1, oc2, oc3, oc4 = st.columns(4)
    opt_cfg["spot_symbol"] = oc1.selectbox("Underlying", ["NIFTY 50", "BANKNIFTY"],
                                           index=0 if opt_cfg.get("spot_symbol", "NIFTY 50") == "NIFTY 50" else 1)
    opt_cfg["option_side"] = oc2.selectbox("Option Side", ["CE", "PE"],
                                           index=0 if opt_cfg.get("option_side", "CE") == "CE" else 1)
    opt_cfg["trade_direction"] = oc3.selectbox("Direction", ["BUY", "SELL"],
                                               index=0 if opt_cfg.get("trade_direction", "BUY") == "BUY" else 1)
    opt_cfg["capital_inr"] = oc4.number_input("Options Capital (₹)", 5000.0, 10000000.0,
                                              float(opt_cfg.get("capital_inr", 200000.0)), 5000.0)

    ob1, ob2 = st.columns(2)
    run_opt_bt = ob1.button("🚀 Run OTM / ATM / ITM Backtest", type="primary", use_container_width=True)
    log_opt_eod = ob2.button("📝 Record Today's Options EOD Step", use_container_width=True)

    if run_opt_bt or "opt_bt_res" not in st.session_state:
        st.session_state.opt_bt_res = opt_mod.run_backtest_since_start(
            start_date_str=bt_start_date,
            base_spot=24500.0 if opt_cfg["spot_symbol"] == "NIFTY 50" else 52000.0,
            capital_inr=float(opt_cfg["capital_inr"]),
            option_side=opt_cfg["option_side"],
            trade_direction=opt_cfg["trade_direction"],
            strike_step=50 if opt_cfg["spot_symbol"] == "NIFTY 50" else 100,
            otm_offset_strikes=int(opt_cfg.get("otm_offset_strikes", 2)),
            itm_offset_strikes=int(opt_cfg.get("itm_offset_strikes", 2)),
            lot_size=75 if opt_cfg["spot_symbol"] == "NIFTY 50" else 30,
            target_profit_pct=float(opt_cfg.get("target_profit_pct", 3.0)),
            max_loss_pct=float(opt_cfg.get("max_loss_pct", 1.5)),
            combo_weights=opt_cfg.get("combo_weights", {"OTM": 0.25, "ATM": 0.35, "ITM": 0.40}),
        )

    opt_bt = st.session_state.opt_bt_res
    if opt_bt and "summary_rows" in opt_bt:
        show_table(pd.DataFrame(opt_bt["summary_rows"]))

    if log_opt_eod:
        spot_now = 24500.0 if opt_cfg["spot_symbol"] == "NIFTY 50" else 52000.0
        rec = opt_mod.record_session_step(opt_state, spot_price=spot_now)
        note("success", f"Recorded Options EOD session: {rec}")

    if opt_state.get("daily_logs"):
        st.markdown("**📅 Options Daily EOD Logs**")
        show_table(pd.DataFrame(opt_state["daily_logs"]).iloc[::-1])


# ---- Tab 8: Alerts (Exact appold.py) ----
with tab_l:
    st.subheader("Alert log / எச்சரிக்கைகள்")
    if st.button("Clear alerts"):
        st.session_state.alert_log = []
        st.session_state.alerted = set()
        st.rerun()
    if not st.session_state.alert_log:
        st.caption("No alerts yet.")
    for ts, msg in st.session_state.alert_log:
        st.write(f"**{ts}** — {msg}")

if st.session_state.speak_queue:
    items = st.session_state.speak_queue
    st.session_state.speak_queue = []
    js = " ".join(f"u=new SpeechSynthesisUtterance({json.dumps(t)});u.lang={json.dumps(lg)};speechSynthesis.speak(u);"
                  for t, lg in items)
    components.html(f"<script>if('speechSynthesis' in window){{{js}}}</script>", height=0)
