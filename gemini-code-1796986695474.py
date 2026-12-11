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
        brk_pct = st.number_input("Brokerage