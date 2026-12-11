from bisect import bisect_left, bisect_right
import html as _html
import io
import json
import re
import threading
import time as _time
from datetime import datetime, time, timedelta
from pathlib import Path
from urllib.parse import quote_plus
import xml.etree.ElementTree as ET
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

# ----------------------------------------------------------------------------
# Config
# ----------------------------------------------------------------------------
IST = ZoneInfo("Asia/Kolkata")
STATE_FILE = Path(__file__).with_name("paper_state.json")
PAPER_DAYS = 30
DEFAULT_CAPITAL = 5000
SQUARE_OFF = time(15, 15)
MAIN_URL = "https://archives.nseindia.com/content/equities/EQUITY_L.csv"
SME_URL = "https://archives.nseindia.com/emerge/corporates/content/SME_EQUITY_L.csv"
FALLBACK = ["RELIANCE", "TCS", "HDFCBANK", "INFY", "ICICIBANK", "SBIN", "ITC", "LT",
            "BHARTIARTL", "TATAMOTORS", "ONGC", "NHPC", "IRFC", "YESBANK", "SUZLON"]

st.set_page_config(page_title="Trading Assistant v2.8", page_icon="📈", layout="wide")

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
    fm = {k: (lambda v, f=f: f.format(v) if pd.notna(v) else "—") for k, f in (fmt or {}).items() if k in df.columns}
    h = df.head(max_rows).to_html(index=False, classes="tbl", border=0, escape=True, formatters=fm)
    for txt, c in (("BUY WATCH", "g"), ("SELL SETUP", "r"), ("WAIT / NO TRADE", "n"), ("TAKE PROFIT", "o"), ("EXIT", "r"), ("HOLD", "n"),
                   ("✅ BUY", "g"), ("⚠️ BUY (careful)", "o"), ("⏳ WAIT", "o"), ("❌ DO NOT BUY", "r")):
        h = h.replace(f">{txt}<", f'><span class="pill {c}">{txt}</span><')
    h = "".join(line.strip() for line in h.splitlines())
    st.markdown(f'<div class="tblwrap">{h}</div>', unsafe_allow_html=True)


# Optional password (set APP_PASSWORD in Streamlit Cloud -> Settings -> Secrets)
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
# Session state
# ----------------------------------------------------------------------------
for k, v in {"alerted": set(), "alert_log": [], "speak_queue": [], "scan": None, "do_scan": False, "live_tick": 0}.items():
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
# Sidebar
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
        auto_max_open = st.number_input("Automatic: max trades open at once", 1, 10, 3, 1)
        live_chart_auto = st.checkbox("📡 Live chart auto-stream", value=True)
        refresh_seconds = st.selectbox("Market-data fetch interval (s)", [15, 30, 60, 120], index=1)
        ui_seconds = st.selectbox("UI refresh (s) — 5 or 10 is gentler on mobile data", [2, 5, 10], index=1)
        compact_chart = st.checkbox("Compact charts (mobile)", value=False)
        st.markdown("**Auto picks**")
        auto_scan = st.checkbox("Auto-scan for picks (no button needed)", value=True)
        scan_every = st.selectbox("Auto-scan every (min)", [3, 5, 10, 15], index=1)
        scan_size = st.selectbox("Stocks per auto-scan", [100, 200, 400, 800, 2000], index=2)
        safe_only = st.checkbox("Picks: safe stocks only (Main Board, EQ, liquid)", value=True)
        pick_n = st.selectbox("Stocks to line up (best first)", [5, 10, 20, 30], index=1)
        st.caption("NSE list blocked? Upload EQUITY_L.csv (Main) and/or SME_EQUITY_L.csv (file name with 'SME' = SME).")
        uploads = st.file_uploader("NSE CSV files", type="csv", accept_multiple_files=True)
        st.caption("Yahoo Finance data is free, unofficial and may be delayed.")
compact_chart = compact_chart or simple
if no_limits:
    max_pos = max_trades_day = loss_limit = auto_max_open = 10**6


def calc_charges(side: str, value: float, product: str) -> float:
    """Charges for ONE order, INDstocks style: brokerage + STT + exchange + SEBI + stamp duty + DP (delivery sell) + 18% GST."""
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
[data-baseweb="stNumberInput"] button { background: __CARD__ !important; }
[data-baseweb="stNumberInput"] button * { color: __FG__ !important; fill: __FG__ !important; }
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

if live_chart_auto and not st.session_state.do_scan:
    st_autorefresh(interval=ui_seconds * 1000, key="ui_refresh")

st.title("Trading Assistant v2.8")
st.caption("Educational paper-trading prototype | No broker orders | Not investment advice | Data may be delayed")

top_l, top_r = st.columns([4, 1])
top_l.caption(f"🕒 IST: {now_ist():%d %b %Y %H:%M:%S} · Refresh window: {refresh_seconds}s · Tick #{st.session_state.live_tick}")
if top_r.button("🔄 Refresh live data", key="force_live_btn"):
    st.session_state.live_tick += 1
    get_ohlc.clear()
    get_tf.clear()
    st.rerun()

with st.expander("❓ How to use — 4 steps / எப்படி பயன்படுத்துவது", expanded=simple):
    st.markdown("""
**1. Choose (left sidebar — on mobile tap the ❯ arrow at top-left):** Intraday, Swing, or Both scanners → price range → search → pick the stock. In Both mode, choose which scanner to view and auto-paper-trade.
**2. Read the big colour box:**
✅ **BUY** = buy now (🔵 buy price, 🔴 stop-loss, 🟢 target are shown) · ⏳ **WAIT** = good stock, wrong time · ❌ **DO NOT BUY** = skip it.
**3. Practice first:** Automatic mode can paper-buy multiple qualifying setups (within configured limits), or use **Paper BUY** manually. Each strategy has its own required rules; every core rule and the shared stop-loss / minimum 1:2 risk:reward checks must pass.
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
# Universe & Daily News Helper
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


@st.cache_data(ttl=1800, max_entries=100, show_spinner=False)
def get_stock_news(symbol: str, company_name: str = "") -> list[dict]:
    """Fetch recent headlines via Google News RSS for informational/risk context."""
    q = quote_plus(f"{symbol} NSE stock" if not company_name else f"{symbol} {company_name[:25]} stock")
    url = f"https://news.google.com/rss/search?q={q}&hl=en-IN&gl=IN&ceid=IN:en"
    try:
        r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=8)
        r.raise_for_status()
        root = ET.fromstring(r.content)
        out = []
        pos_w = ("surge", "jumps", "profit", "order", "win", "growth", "rally", "buy", "upgrade", "dividend")
        neg_w = ("fall", "falls", "drop", "loss", "probe", "fraud", "ban", "penalty", "downgrade", "weak", "warning")
        for item in root.findall("./channel/item")[:6]:
            title = (item.findtext("title") or "").strip()
            pub = (item.findtext("pubDate") or "").strip()
            link = (item.findtext("link") or "").strip()
            low = title.lower()
            sent = "Neutral"
            if any(w in low for w in pos_w) and not any(w in low for w in neg_w):
                sent = "Positive"
            elif any(w in low for w in neg_w) and not any(w in low for w in pos_w):
                sent = "Negative / Caution"
            if title:
                out.append({"title": title, "pubDate": pub[:16], "sentiment": sent, "link": link})
        return out
    except Exception:
        return []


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
bucket = int(_time.time() // refresh_seconds) + int(st.session_state.live_tick) * 100000


# ----------------------------------------------------------------------------
# Data + indicators
# ----------------------------------------------------------------------------
def flatten(df: pd.DataFrame) -> pd.DataFrame:
    if isinstance(df.columns, pd.MultiIndex):
        df = df.copy()
        df.columns = df.columns.get_level_values(0)
    return df


@st.cache_data(ttl=120, max_entries=300, show_spinner=False)
def get_ohlc(tk: str, per: str, itv: str, bucket_: int) -> pd.DataFrame:
    df = yf.download(tk, period=per, interval=itv, auto_adjust=True, progress=False, threads=False)
    return flatten(df).dropna()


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
# Paper trading engine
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
    return float(sum(c["pnl"] for c in st.session_state.paper["closed"] if str(c.get("exit_time", ""))[:10] == t))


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
    s["cash"] -= cost +