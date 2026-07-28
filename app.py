"""
Buffett Stock Ratings - rates S&P 500 and global companies against value-investing criteria
and ranks them, using live Yahoo Finance financial statements.
"""

import streamlit as st
import pandas as pd

import plotly.graph_objects as go
from datetime import datetime, timedelta
import numpy as np
import difflib
import os
import random
import re
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import universes

# Try to import yfinance
try:
    import yfinance as yf
    # Fix for Yahoo Finance authentication issue
    yf.set_tz_cache_location("/tmp/yfinance_cache")
    YFINANCE_AVAILABLE = True
except ImportError:
    YFINANCE_AVAILABLE = False

def _data_dir() -> str:
    """Somewhere writable that survives restarts.

    Inside a packaged .app the bundle is a temp directory that is wiped on
    every launch, so the cache has to live in the user's Application Support.
    """
    if getattr(sys, "frozen", False):
        path = os.path.expanduser("~/Library/Application Support/Buffett Stock Ratings")
    else:
        path = os.path.dirname(os.path.abspath(__file__))
    try:
        os.makedirs(path, exist_ok=True)
    except OSError:
        path = os.path.expanduser("~")
    return path


# Ratings are cached on disk so a 500-company scan is a one-time cost.
# Financial statements only change quarterly, so a week is a safe lifetime.
CACHE_PATH = os.path.join(_data_dir(), ".ratings_cache.json")
CACHE_TTL_SECONDS = 7 * 24 * 3600

# The watchlist and preferences are the user's own data, kept beside the cache
# but never cleared with it.
WATCHLIST_PATH = os.path.join(_data_dir(), "watchlist.json")
PREFS_PATH = os.path.join(_data_dir(), "preferences.json")


def load_watchlist() -> list:
    """Tickers the user has starred, in the order they added them"""
    try:
        with open(WATCHLIST_PATH) as f:
            saved = json.load(f)
    except (OSError, ValueError):
        return []
    seen, tickers = set(), []
    for item in saved if isinstance(saved, list) else []:
        symbol = str(item).upper().strip()
        if symbol and symbol not in seen:
            seen.add(symbol)
            tickers.append(symbol)
    return tickers


def save_watchlist(tickers: list):
    try:
        with open(WATCHLIST_PATH, "w") as f:
            json.dump(tickers, f, indent=2)
    except OSError:
        pass


def load_prefs() -> dict:
    try:
        with open(PREFS_PATH) as f:
            prefs = json.load(f)
        return prefs if isinstance(prefs, dict) else {}
    except (OSError, ValueError):
        return {}


def save_prefs(prefs: dict):
    try:
        with open(PREFS_PATH, "w") as f:
            json.dump(prefs, f, indent=2)
    except OSError:
        pass


def suggest_ticker(symbol: str):
    """Best guess at what someone meant by a ticker that doesn't exist.

    Raw difflib is a poor judge here — it rates PPL a closer match to APPL
    than AAPL is, because PPL is wholly contained in it. So company names are
    checked first, then ticker candidates are re-ranked with a bonus for
    sharing the first letter and the length.
    """
    names = universes.COMPANY_NAMES
    lowered = symbol.lower()

    # Someone typing a company name rather than a ticker
    if len(symbol) > 4:
        for candidate, name in names.items():
            if name.lower().startswith(lowered):
                return candidate
        close = difflib.get_close_matches(
            lowered, [n.lower() for n in names.values()], n=1, cutoff=0.75
        )
        if close:
            for candidate, name in names.items():
                if name.lower() == close[0]:
                    return candidate

    candidates = difflib.get_close_matches(symbol, list(names.keys()), n=6, cutoff=0.5)
    if not candidates:
        return None

    def rank(candidate):
        # Length is weighted heavily: a mistyped ticker is usually a swapped or
        # doubled letter, not a dropped one. Without it APPL resolves to APP
        # (AppLovin, a real ticker) rather than AAPL, purely because APP is a
        # substring and so scores a higher raw ratio.
        return (
            difflib.SequenceMatcher(None, symbol, candidate).ratio()
            + (0.15 if candidate[0] == symbol[0] else 0)
            + (0.25 if len(candidate) == len(symbol) else 0)
        )

    return max(candidates, key=rank)


def validate_tickers(raw: list) -> tuple:
    """Sort proposed tickers into real ones and duds, with a suggestion each.

    Anything in the constituent lists is accepted without a network call.
    Everything else has to come back with a price from Yahoo.
    """
    proposed, seen = [], set()
    for item in raw:
        symbol = str(item).upper().strip()
        if symbol and symbol not in seen:
            seen.add(symbol)
            proposed.append(symbol)

    good = [s for s in proposed if s in universes.COMPANY_NAMES]
    unknown = [s for s in proposed if s not in universes.COMPANY_NAMES]

    bad = {}
    if unknown:
        prices = fetch_prices_bulk(unknown)
        for symbol in unknown:
            if prices.get(symbol):
                good.append(symbol)
            else:
                bad[symbol] = suggest_ticker(symbol)
    return good, bad


def watchlist_add(symbols) -> int:
    """Star one or more tickers. Returns how many were newly added."""
    if isinstance(symbols, str):
        symbols = [symbols]
    current = st.session_state.setdefault("watchlist", load_watchlist())
    added = 0
    for raw in symbols:
        symbol = str(raw).upper().strip()
        if symbol and symbol not in current:
            current.append(symbol)
            added += 1
    if added:
        save_watchlist(current)
    return added


def watchlist_remove(symbol: str):
    current = st.session_state.setdefault("watchlist", load_watchlist())
    symbol = symbol.upper().strip()
    if symbol in current:
        current.remove(symbol)
        save_watchlist(current)

# Page configuration
st.set_page_config(
    page_title="Buffett Stock Ratings",
    page_icon="📈",
    layout="wide",
    initial_sidebar_state="expanded"
)

# Custom CSS for styling
st.markdown("""
<style>
    /* Main theme colors */
    :root {
        --primary-gold: #D4AF37;
        --dark-green: #1B4D3E;
        --cream: #F5F5DC;
        --dark-bg: #0E1117;
    }
    
    /* Header styling */
    .main-header {
        font-size: 2.5rem;
        font-weight: 700;
        color: #D4AF37;
        text-align: center;
        padding: 1rem;
        border-bottom: 3px solid #D4AF37;
        margin-bottom: 2rem;
    }
    
    .sub-header {
        font-size: 1.1rem;
        color: #888;
        text-align: center;
        margin-top: -1.5rem;
        margin-bottom: 2rem;
    }
    
    /* Metric cards */
    .metric-card {
        background: linear-gradient(135deg, #1a1a2e 0%, #16213e 100%);
        border-radius: 12px;
        padding: 1.5rem;
        border-left: 4px solid #D4AF37;
        margin-bottom: 1rem;
    }
    
    .metric-pass {
        border-left-color: #00C853 !important;
    }
    
    .metric-fail {
        border-left-color: #FF5252 !important;
    }
    
    .metric-neutral {
        border-left-color: #FFC107 !important;
    }
    
    /* Status badges */
    .status-pass {
        background-color: #00C853;
        color: white;
        padding: 0.25rem 0.75rem;
        border-radius: 20px;
        font-weight: 600;
        font-size: 0.85rem;
    }
    
    .status-fail {
        background-color: #FF5252;
        color: white;
        padding: 0.25rem 0.75rem;
        border-radius: 20px;
        font-weight: 600;
        font-size: 0.85rem;
    }
    
    .status-neutral {
        background-color: #FFC107;
        color: black;
        padding: 0.25rem 0.75rem;
        border-radius: 20px;
        font-weight: 600;
        font-size: 0.85rem;
    }
    
    /* Section headers */
    .section-header {
        font-size: 1.5rem;
        font-weight: 600;
        color: #D4AF37;
        border-bottom: 2px solid #333;
        padding-bottom: 0.5rem;
        margin-top: 2rem;
        margin-bottom: 1rem;
    }
    
    /* Info boxes */
    .buffett-quote {
        background: linear-gradient(135deg, #1B4D3E 0%, #0d2818 100%);
        border-radius: 10px;
        padding: 1.5rem;
        margin: 1rem 0;
        border-left: 4px solid #D4AF37;
        font-style: italic;
    }
    
    /* Table styling */
    .dataframe {
        font-size: 0.9rem;
    }
    
    /* Tabs styling */
    .stTabs [data-baseweb="tab-list"] {
        gap: 2rem;
    }
    
    .stTabs [data-baseweb="tab"] {
        font-size: 1.1rem;
        font-weight: 600;
    }
</style>
""", unsafe_allow_html=True)

# Warren Buffett's ratio thresholds and explanations
BUFFETT_RATIOS = {
    "income_statement": {
        "gross_margin": {
            "name": "Gross Margin",
            "threshold": 0.40,
            "rule": "≥ 40%",
            "comparison": ">=",
            "logic": "Signals the company isn't competing on price. High margins indicate a durable competitive advantage (moat)."
        },
        "sga_margin": {
            "name": "SG&A Expense Margin",
            "threshold": 0.30,
            "rule": "≤ 30%",
            "comparison": "<=",
            "logic": "Wide-moat companies don't need to spend a lot on overhead to operate. Low SG&A relative to gross profit indicates efficiency."
        },
        "rd_margin": {
            "name": "R&D Expense Margin",
            "threshold": 0.30,
            "rule": "≤ 30%",
            "comparison": "<=",
            "logic": "R&D expenses don't always create value for shareholders. Companies overly dependent on R&D may lack sustainable advantages."
        },
        "depreciation_margin": {
            "name": "Depreciation Margin",
            "threshold": 0.10,
            "rule": "≤ 10%",
            "comparison": "<=",
            "logic": "Buffett doesn't like businesses that need to invest heavily in depreciating assets to maintain their competitive advantage."
        },
        "interest_expense_margin": {
            "name": "Interest Expense Margin",
            "threshold": 0.15,
            "rule": "≤ 15%",
            "comparison": "<=",
            "logic": "Great businesses don't need debt to finance themselves. Low interest expense indicates financial strength."
        },
        "tax_rate": {
            "name": "Effective Tax Rate",
            "threshold": 0.15,
            "rule": "≥ 15% (Paying Fair Share)",
            "comparison": ">=",
            "logic": "Great businesses are so profitable that they are forced to pay their full tax load. Very low rates may indicate accounting tricks or unsustainable tax strategies."
        },
        "net_margin": {
            "name": "Net Margin",
            "threshold": 0.20,
            "rule": "≥ 20%",
            "comparison": ">=",
            "logic": "Great companies convert 20% or more of their revenue into net income. This indicates exceptional business quality."
        },
        "eps_growth": {
            "name": "EPS Growth",
            "threshold": 0,
            "rule": "Positive & Growing",
            "comparison": ">",
            "logic": "Great companies increase profits every year. Consistent EPS growth indicates a sustainable competitive advantage."
        }
    },
    "balance_sheet": {
        "debt_to_equity": {
            "name": "Debt to Equity Ratio",
            "threshold": 0.80,
            "rule": "≤ 80%",
            "comparison": "<=",
            "logic": "Conservative leverage indicates financial stability. Companies with low debt can weather economic storms better."
        },
        "cash_to_debt": {
            "name": "Cash to Debt Ratio",
            "threshold": 1.0,
            "rule": "≥ 1.0x",
            "comparison": ">=",
            "logic": "Companies with more cash than debt have strong financial positions and flexibility for opportunities."
        },
        "retained_earnings_growth": {
            "name": "Retained Earnings Growth",
            "threshold": 0,
            "rule": "Positive & Growing",
            "comparison": ">",
            "logic": "Growing retained earnings indicate the company is reinvesting profits effectively and building shareholder value."
        },
        "preferred_stock_ratio": {
            "name": "Preferred Stock to Equity",
            "threshold": 0.05,
            "rule": "≤ 5% or None",
            "comparison": "<=",
            "logic": "Buffett prefers simple capital structures. Preferred stock is a prior claim on earnings before common stockholders, diluting shareholder value."
        },
        "treasury_stock_ratio": {
            "name": "Treasury Stock (Buybacks)",
            "threshold": 0,
            "rule": "> $0 (Has Buybacks)",
            "comparison": ">",
            "logic": "Treasury stock represents shares the company has repurchased. Buffett approves of buybacks when done at sensible prices—it increases per-share intrinsic value for remaining shareholders."
        },
        "roe": {
            "name": "Return on Equity (ROE)",
            "threshold": 0.15,
            "rule": "≥ 15%",
            "comparison": ">=",
            "logic": "ROE measures how efficiently a company uses shareholder equity to generate profits. Buffett seeks companies consistently earning 15%+ ROE—a sign of durable competitive advantage."
        }
    },
    "cash_flow": {
        "capex_margin": {
            "name": "CapEx to Net Income",
            "threshold": 0.50,
            "rule": "≤ 50%",
            "comparison": "<=",
            "logic": "Companies that don't need heavy capital expenditures to maintain their business generate more free cash flow for shareholders."
        }
    }
}


def fetch_prices_bulk(symbols: list, on_progress=None) -> dict:
    """Last close for every symbol in one batched request.

    Measured: fast_info costs 0.6s per company, more than all three financial
    statements together. Downloading the whole universe's prices at once turns
    hundreds of those calls into one.
    """
    if not YFINANCE_AVAILABLE or not symbols:
        return {}

    prices = {}

    def download_chunk(chunk: list):
        try:
            data = yf.download(
                tickers=" ".join(chunk),
                period="5d",
                interval="1d",
                progress=False,
                auto_adjust=True,
                threads=False,  # our own chunking is gentler than yfinance's
            )
        except Exception:
            return
        if data is None or data.empty:
            return
        try:
            closes = data["Close"]
        except (KeyError, TypeError):
            return

        # One symbol comes back as a Series, many as a DataFrame
        if isinstance(closes, pd.Series):
            clean = closes.dropna()
            if len(clean) and len(chunk) == 1:
                prices[chunk[0]] = float(clean.iloc[-1])
            return

        for sym in closes.columns:
            try:
                clean = closes[sym].dropna()
                if len(clean):
                    prices[str(sym)] = float(clean.iloc[-1])
            except Exception:
                continue

    CHUNK = 100
    chunks = [symbols[i:i + CHUNK] for i in range(0, len(symbols), CHUNK)]
    for done, chunk in enumerate(chunks, start=1):
        download_chunk(chunk)
        if on_progress:
            on_progress(done / len(chunks))

    # A partially throttled batch leaves holes; one gentle retry fills them
    missing = [s for s in symbols if s not in prices]
    if missing:
        time.sleep(2)
        for i in range(0, len(missing), 25):
            download_chunk(missing[i:i + 25])
    if on_progress:
        on_progress(1.0)

    return prices


def light_info(symbol: str, price=None) -> dict:
    """Name, sector and quote for a scan, without touching the network.

    Names and sectors come from the constituent list; the price is supplied by
    the one bulk download; market cap is derived from shares outstanding on the
    balance sheet we already fetched.
    """
    return {
        "longName": universes.COMPANY_NAMES.get(symbol, symbol),
        "sector": universes.SECTORS.get(symbol, "N/A"),
        "country": universes.COUNTRIES.get(symbol, "United States"),
        "currentPrice": price,
    }


def get_stock_data(symbol: str, light: bool = False, price=None) -> dict:
    """Fetch live financial statements and quote data from Yahoo Finance.

    `light` skips the price history and the heavy info blob — during a scan of
    hundreds of companies those are pure waste and the extra requests are what
    tips Yahoo into rate-limiting.
    """

    if YFINANCE_AVAILABLE:
        try:
            stock = yf.Ticker(symbol)

            # Get financial statements with error handling
            try:
                income_stmt = stock.income_stmt
            except Exception:
                income_stmt = None

            try:
                balance_sheet = stock.balance_sheet
            except Exception:
                balance_sheet = None

            try:
                cash_flow = stock.cashflow
            except Exception:
                cash_flow = None

            if light:
                info = light_info(symbol, price)
                history = None
                # Market cap without an extra request: shares on the balance
                # sheet times today's price. Shares are as of the last annual
                # report, so treat this as approximate.
                shares = safe_get(balance_sheet, [
                    "Ordinary Shares Number", "Share Issued",
                    "Common Stock Shares Outstanding",
                ])
                if shares and price:
                    info["marketCap"] = shares * price
            else:
                # Get basic info with error handling
                try:
                    info = stock.info
                    if not info or len(info) < 5:  # Empty or minimal info dict
                        raise ValueError("No valid info returned")
                except Exception:
                    info = {"longName": symbol, "symbol": symbol}

                # Get historical data for price chart
                try:
                    history = stock.history(period="2y")
                except Exception:
                    history = None

            # Check if we got valid data
            if income_stmt is not None and not income_stmt.empty:
                return {
                    "info": info,
                    "income_stmt": income_stmt,
                    "balance_sheet": balance_sheet,
                    "cash_flow": cash_flow,
                    "history": history,
                    "success": True,
                }
            else:
                # An empty frame means throttling far more often than it means
                # a company genuinely files nothing, so don't claim the latter.
                return {
                    "success": False,
                    "error": "Yahoo returned no statements (usually rate-limiting; retry shortly)."
                }

        except Exception as e:
            error_msg = str(e)
            if "401" in error_msg or "Unauthorized" in error_msg or "Crumb" in error_msg:
                return {
                    "success": False,
                    "error": "Yahoo Finance rate limit or auth error — wait a moment and refresh."
                }
            return {
                "success": False,
                "error": f"Error fetching {symbol}: {error_msg}"
            }

    # Return error if no data available
    return {
        "success": False,
        "error": "yfinance is not installed — run: pip install -r requirements.txt"
    }


def safe_get(df: pd.DataFrame, keys: list, column_idx: int = 0):
    """Safely get a value from a DataFrame with multiple possible key names"""
    if df is None or df.empty:
        return None
    
    for key in keys:
        if key in df.index:
            try:
                value = df.loc[key].iloc[column_idx]
                if pd.notna(value):
                    return float(value)
            except:
                continue
    return None


def calculate_buffett_ratios(data: dict) -> dict:
    """Calculate all Warren Buffett ratios from financial data"""
    income_stmt = data.get("income_stmt")
    balance_sheet = data.get("balance_sheet")
    cash_flow = data.get("cash_flow")
    
    ratios = {
        "income_statement": {},
        "balance_sheet": {},
        "cash_flow": {}
    }
    
    # ===== INCOME STATEMENT RATIOS =====
    if income_stmt is not None and not income_stmt.empty:
        # Get key values
        revenue = safe_get(income_stmt, ["Total Revenue", "Revenue"])
        gross_profit = safe_get(income_stmt, ["Gross Profit"])
        sga = safe_get(income_stmt, ["Selling General And Administration", "SG&A", "Selling And Marketing Expense"])
        rd = safe_get(income_stmt, ["Research And Development", "R&D"])
        depreciation = safe_get(income_stmt, ["Reconciled Depreciation", "Depreciation", "Depreciation And Amortization"])
        operating_income = safe_get(income_stmt, ["Operating Income", "EBIT"])
        interest_expense = safe_get(income_stmt, ["Interest Expense", "Interest Expense Non Operating"])
        pretax_income = safe_get(income_stmt, ["Pretax Income", "Income Before Tax"])
        tax_provision = safe_get(income_stmt, ["Tax Provision", "Income Tax Expense"])
        net_income = safe_get(income_stmt, ["Net Income", "Net Income Common Stockholders"])
        
        # Basic EPS for current and previous year
        eps_current = safe_get(income_stmt, ["Basic EPS", "Diluted EPS"], 0)
        eps_previous = safe_get(income_stmt, ["Basic EPS", "Diluted EPS"], 1)
        
        # Calculate ratios
        # 1. Gross Margin
        if revenue and gross_profit:
            ratios["income_statement"]["gross_margin"] = gross_profit / revenue
        
        # 2. SG&A Margin
        if gross_profit and sga:
            ratios["income_statement"]["sga_margin"] = sga / gross_profit
        elif gross_profit:
            ratios["income_statement"]["sga_margin"] = 0  # No SG&A reported
        
        # 3. R&D Margin
        if gross_profit and rd:
            ratios["income_statement"]["rd_margin"] = rd / gross_profit
        elif gross_profit:
            ratios["income_statement"]["rd_margin"] = 0  # No R&D reported
        
        # 4. Depreciation Margin
        if gross_profit and depreciation:
            ratios["income_statement"]["depreciation_margin"] = depreciation / gross_profit
        
        # 5. Interest Expense Margin
        if operating_income and interest_expense:
            ratios["income_statement"]["interest_expense_margin"] = abs(interest_expense) / operating_income
        elif operating_income:
            ratios["income_statement"]["interest_expense_margin"] = 0  # No interest expense
        
        # 6. Effective Tax Rate
        if pretax_income and tax_provision and pretax_income > 0:
            ratios["income_statement"]["tax_rate"] = tax_provision / pretax_income
        
        # 7. Net Margin
        if revenue and net_income:
            ratios["income_statement"]["net_margin"] = net_income / revenue
        
        # 8. EPS Growth
        if eps_current and eps_previous and eps_previous != 0:
            ratios["income_statement"]["eps_growth"] = (eps_current - eps_previous) / abs(eps_previous)
    
    # ===== BALANCE SHEET RATIOS =====
    if balance_sheet is not None and not balance_sheet.empty:
        # Get key values
        total_debt = safe_get(balance_sheet, ["Total Debt", "Long Term Debt", "Total Liabilities Net Minority Interest"])
        total_equity = safe_get(balance_sheet, ["Total Equity Gross Minority Interest", "Stockholders Equity", "Total Stockholder Equity"])
        cash = safe_get(balance_sheet, ["Cash And Cash Equivalents", "Cash Cash Equivalents And Short Term Investments", "Cash"])
        retained_earnings_current = safe_get(balance_sheet, ["Retained Earnings"], 0)
        retained_earnings_previous = safe_get(balance_sheet, ["Retained Earnings"], 1)
        
        # Calculate ratios
        # 1. Debt to Equity
        if total_equity and total_debt and total_equity != 0:
            ratios["balance_sheet"]["debt_to_equity"] = total_debt / total_equity
        
        # 2. Cash to Debt
        if cash and total_debt and total_debt != 0:
            ratios["balance_sheet"]["cash_to_debt"] = cash / total_debt
        elif cash and (not total_debt or total_debt == 0):
            ratios["balance_sheet"]["cash_to_debt"] = float('inf')  # No debt is great!
        
        # 3. Retained Earnings Growth
        if retained_earnings_current and retained_earnings_previous and retained_earnings_previous != 0:
            ratios["balance_sheet"]["retained_earnings_growth"] = (retained_earnings_current - retained_earnings_previous) / abs(retained_earnings_previous)
        
        # 4. Preferred Stock Ratio
        preferred_stock = safe_get(balance_sheet, ["Preferred Stock", "Preferred Securities Outside Stock Equity", "Redeemable Preferred Stock"])
        if total_equity and total_equity != 0:
            if preferred_stock:
                ratios["balance_sheet"]["preferred_stock_ratio"] = abs(preferred_stock) / total_equity
            else:
                ratios["balance_sheet"]["preferred_stock_ratio"] = 0  # No preferred stock - ideal
        
        # 5. Treasury Stock (Share Buybacks)
        treasury_stock = safe_get(balance_sheet, ["Treasury Stock", "Treasury Shares Number"])
        if treasury_stock is not None:
            # Treasury stock is typically negative on balance sheet
            ratios["balance_sheet"]["treasury_stock_ratio"] = abs(treasury_stock) if treasury_stock else 0
        else:
            ratios["balance_sheet"]["treasury_stock_ratio"] = 0  # No buybacks recorded
        
        # 6. Return on Equity (ROE)
        # Need net income from income statement
        if income_stmt is not None and not income_stmt.empty:
            net_income = safe_get(income_stmt, ["Net Income", "Net Income Common Stockholders"])
            if net_income and total_equity and total_equity != 0:
                ratios["balance_sheet"]["roe"] = net_income / total_equity
    
    # ===== CASH FLOW RATIOS =====
    if cash_flow is not None and not cash_flow.empty:
        # Get key values
        capex = safe_get(cash_flow, ["Capital Expenditure", "Capital Expenditures"])
        operating_cash_flow = safe_get(cash_flow, ["Operating Cash Flow", "Cash Flow From Continuing Operating Activities"])
        net_income_cf = safe_get(cash_flow, ["Net Income", "Net Income From Continuing Operations"])
        
        # Calculate CapEx Margin
        if capex and net_income_cf and net_income_cf != 0:
            ratios["cash_flow"]["capex_margin"] = abs(capex) / net_income_cf
    
    return ratios


def evaluate_ratio(value: float, threshold: float, comparison: str) -> str:
    """Evaluate if a ratio passes Buffett's criteria"""
    if value is None:
        return "neutral"
    
    if comparison == ">=":
        return "pass" if value >= threshold else "fail"
    elif comparison == "<=":
        return "pass" if value <= threshold else "fail"
    elif comparison == ">":
        return "pass" if value > threshold else "fail"
    elif comparison == "<":
        return "pass" if value < threshold else "fail"
    else:  # info
        return "neutral"


def format_percentage(value: float) -> str:
    """Format a decimal as percentage"""
    if value is None:
        return "N/A"
    if value == float('inf'):
        return "∞ (No Debt)"
    return f"{value * 100:.2f}%"


def format_ratio(value: float) -> str:
    """Format a ratio value"""
    if value is None:
        return "N/A"
    if value == float('inf'):
        return "∞ (No Debt)"
    return f"{value:.2f}x"


def format_currency(value: float) -> str:
    """Format a large number as currency (in billions)"""
    if value is None:
        return "N/A"
    if value == 0:
        return "$0 (No Buybacks)"
    if abs(value) >= 1e9:
        return f"${abs(value) / 1e9:.2f}B"
    elif abs(value) >= 1e6:
        return f"${abs(value) / 1e6:.2f}M"
    else:
        return f"${abs(value):,.0f}"


def display_ratio_card(name: str, value: float, rule: str, logic: str, comparison: str, threshold: float, is_percentage: bool = True, format_type: str = None):
    """Display a single ratio as a styled card
    
    Args:
        format_type: 'percentage', 'ratio', or 'currency' (overrides is_percentage if provided)
    """
    status = evaluate_ratio(value, threshold, comparison)
    
    # Determine formatting
    if format_type == "currency":
        formatted_value = format_currency(value)
    elif format_type == "ratio" or not is_percentage:
        formatted_value = format_ratio(value)
    else:
        formatted_value = format_percentage(value)
    
    status_class = f"status-{status}"
    metric_class = f"metric-{status}"
    
    status_text = "✓ PASS" if status == "pass" else ("✗ FAIL" if status == "fail" else "ℹ INFO")
    
    st.markdown(f"""
    <div class="metric-card {metric_class}">
        <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 0.5rem;">
            <h4 style="margin: 0; color: #D4AF37;">{name}</h4>
            <span class="{status_class}">{status_text}</span>
        </div>
        <div style="display: flex; justify-content: space-between; align-items: baseline; margin-bottom: 0.75rem;">
            <span style="font-size: 2rem; font-weight: bold; color: white;">{formatted_value}</span>
            <span style="color: #888;">Rule: {rule}</span>
        </div>
        <p style="color: #aaa; font-size: 0.9rem; margin: 0;">{logic}</p>
    </div>
    """, unsafe_allow_html=True)


def create_gauge_chart(value: float, threshold: float, title: str, comparison: str):
    """Create a gauge chart for a ratio"""
    if value is None:
        return None
    
    # Determine color based on pass/fail
    status = evaluate_ratio(value, threshold, comparison)
    color = "#00C853" if status == "pass" else "#FF5252"
    
    # Create gauge
    fig = go.Figure(go.Indicator(
        mode="gauge+number",
        value=value * 100,
        number={'suffix': '%', 'font': {'size': 24}},
        title={'text': title, 'font': {'size': 14}},
        gauge={
            'axis': {'range': [0, 100], 'tickwidth': 1},
            'bar': {'color': color},
            'steps': [
                {'range': [0, threshold * 100], 'color': 'rgba(0, 200, 83, 0.3)' if comparison == "<=" else 'rgba(255, 82, 82, 0.3)'},
                {'range': [threshold * 100, 100], 'color': 'rgba(255, 82, 82, 0.3)' if comparison == "<=" else 'rgba(0, 200, 83, 0.3)'}
            ],
            'threshold': {
                'line': {'color': "#D4AF37", 'width': 4},
                'thickness': 0.75,
                'value': threshold * 100
            }
        }
    ))
    
    fig.update_layout(
        height=200,
        margin=dict(l=20, r=20, t=50, b=20),
        paper_bgcolor='rgba(0,0,0,0)',
        font={'color': 'white'}
    )
    
    return fig


def calculate_buffett_score(ratios: dict) -> tuple:
    """Calculate overall Buffett score"""
    total = 0
    passed = 0
    
    for category, metrics in BUFFETT_RATIOS.items():
        for ratio_key, ratio_info in metrics.items():
            if ratio_info["comparison"] != "info":
                total += 1
                if category in ratios and ratio_key in ratios[category]:
                    value = ratios[category][ratio_key]
                    if evaluate_ratio(value, ratio_info["threshold"], ratio_info["comparison"]) == "pass":
                        passed += 1
    
    return passed, total


# ============================================================================
# STOCK RANKINGS (screen a whole universe and sort by Buffett score)
# ============================================================================

STOCK_UNIVERSES = universes.build_universes()

# Genuine, widely documented Buffett lines — shareholder letters, annual
# meetings and interviews. No invented quotes.
BUFFETT_QUOTES = [
    "Only when the tide goes out do you discover who's been swimming naked.",
    "Price is what you pay. Value is what you get.",
    "Rule No. 1: Never lose money. Rule No. 2: Never forget Rule No. 1.",
    "Be fearful when others are greedy and greedy when others are fearful.",
    "It's far better to buy a wonderful company at a fair price than a fair "
    "company at a wonderful price.",
    "The stock market is a device for transferring money from the impatient "
    "to the patient.",
    "If you've been playing poker for half an hour and you still don't know "
    "who the patsy is, you're the patsy.",
    "Beware of geeks bearing formulas.",
    "Predicting rain doesn't count. Building arks does.",
    "Our favorite holding period is forever.",
    "Risk comes from not knowing what you're doing.",
    "Diversification is protection against ignorance. It makes little sense "
    "if you know what you are doing.",
    "I don't look to jump over seven-foot bars; I look around for one-foot "
    "bars that I can step over.",
    "In the business world, the rearview mirror is always clearer than the "
    "windshield.",
    "When a management with a reputation for brilliance tackles a business "
    "with a reputation for bad economics, it is the reputation of the "
    "business that remains intact.",
    "Wall Street is the only place that people ride to in a Rolls-Royce to "
    "get advice from those who take the subway.",
    "Should you find yourself in a chronically leaking boat, energy devoted "
    "to changing vessels is likely to be more productive than energy devoted "
    "to patching leaks.",
    "It takes 20 years to build a reputation and five minutes to ruin it.",
    "Someone's sitting in the shade today because someone planted a tree a "
    "long time ago.",
    "Games are won by players who focus on the playing field, not by those "
    "whose eyes are glued to the scoreboard.",
    "Life is like a snowball. The important thing is finding wet snow and a "
    "really long hill.",
    "You only have to do a very few things right in your life so long as you "
    "don't do too many things wrong.",
    "Cash combined with courage in a crisis is priceless.",
    "Time is the friend of the wonderful company, the enemy of the mediocre.",
]

# Which quote fits a given grade
GRADE_QUIPS = {
    "A+": "Time is the friend of the wonderful company, the enemy of the mediocre.",
    "A": "It's far better to buy a wonderful company at a fair price than a fair company at a wonderful price.",
    "B": "You only have to do a very few things right in your life so long as you don't do too many things wrong.",
    "C": "In the business world, the rearview mirror is always clearer than the windshield.",
    "D": "Should you find yourself in a chronically leaking boat, energy devoted to changing vessels is likely to be more productive than energy devoted to patching leaks.",
    "F": "Only when the tide goes out do you discover who's been swimming naked.",
}


def quote_of_the_moment(seed=None) -> str:
    """One quote per page load, or a stable one for a given seed"""
    if seed is None:
        return random.choice(BUFFETT_QUOTES)
    return BUFFETT_QUOTES[hash(str(seed)) % len(BUFFETT_QUOTES)]


def render_quote(text: str, size: str = "1.15rem"):
    """The house quote card"""
    st.markdown(
        f"""
        <div class="buffett-quote">
            <p style="font-size: {size}; margin: 0 0 0.6rem 0;">&ldquo;{text}&rdquo;</p>
            <p style="text-align: right; color: #D4AF37; margin: 0; font-style: normal;
                      font-weight: 600;">— Warren Buffett</p>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_watchlist_panel(watchlist: list, cache: dict, failed: set = ()):
    """A card per starred company: grade, rating and price at a glance."""
    if not watchlist:
        return []

    rated = [(sym, cache.get(sym)) for sym in watchlist]
    unrated = [sym for sym, row in rated if not row or row.get("error")]

    st.markdown(
        f'<h4 class="section-header">⭐ Your Watchlist '
        f'<span style="color:#666;font-size:1rem;font-weight:400;">'
        f'— {len(watchlist) - len(unrated)} of {len(watchlist)} rated</span></h4>',
        unsafe_allow_html=True
    )

    PER_ROW = 4
    for start in range(0, len(rated), PER_ROW):
        chunk = rated[start:start + PER_ROW]
        columns = st.columns(PER_ROW)
        for column, (sym, row) in zip(columns, chunk):
            with column:
                if row and not row.get("error"):
                    score = row.get("Score") or 0
                    colour = buffett_score_color(score)
                    price = row.get("Price")
                    price_text = f"${price:,.2f}" if price else "—"
                    name = str(row.get("Company") or sym)[:26]
                    st.markdown(
                        f"""
                        <div class="metric-card" style="border-left-color:{colour};
                             padding:1rem 1.1rem; margin-bottom:0.6rem;">
                            <div style="font-size:1.25rem;font-weight:700;color:#D4AF37;">{sym}</div>
                            <div style="font-size:0.78rem;color:#777;height:1.1rem;
                                        overflow:hidden;">{name}</div>
                            <div style="display:flex;align-items:baseline;gap:0.5rem;
                                        margin-top:0.5rem;">
                                <span style="font-size:2rem;font-weight:700;color:{colour};">
                                    {row.get('Grade', '?')}</span>
                                <span style="font-size:1rem;color:#aaa;">{score:.0f}%</span>
                            </div>
                            <div style="color:#666;font-size:0.85rem;margin-top:0.3rem;">
                                {row.get('Passed', '?')}/15 · {price_text}
                            </div>
                        </div>
                        """,
                        unsafe_allow_html=True
                    )
                else:
                    # Distinguish "we haven't looked yet" from "we looked and
                    # Yahoo has nothing" — the latter usually means a typo
                    bad = sym in failed
                    st.markdown(
                        f"""
                        <div class="metric-card" style="border-left-color:{'#FF5252' if bad else '#444'};
                             padding:1rem 1.1rem; margin-bottom:0.6rem;">
                            <div style="font-size:1.25rem;font-weight:700;color:#D4AF37;">{sym}</div>
                            <div style="font-size:0.78rem;color:#777;height:1.1rem;">
                                {'no data — check the ticker' if bad else 'not rated yet'}</div>
                            <div style="font-size:2rem;font-weight:700;
                                        color:{'#FF5252' if bad else '#444'};
                                        margin-top:0.5rem;">{'✕' if bad else '—'}</div>
                            <div style="color:#666;font-size:0.85rem;margin-top:0.3rem;">
                                {'not on Yahoo Finance' if bad else 'rate it below'}
                            </div>
                        </div>
                        """,
                        unsafe_allow_html=True
                    )

    return unrated


def load_disk_cache() -> dict:
    """Previously scored companies, dropping anything past its lifetime"""
    try:
        with open(CACHE_PATH) as f:
            raw = json.load(f)
    except (OSError, ValueError):
        return {}
    cutoff = time.time() - CACHE_TTL_SECONDS
    return {
        sym: row for sym, row in raw.items()
        if isinstance(row, dict)
        and not row.get("error")  # drop failures written by older builds
        and row.get("_fetched_at", 0) > cutoff
    }


def save_disk_cache(cache: dict):
    """Persist ratings so a 500-company scan only has to happen once.

    Only successful ratings are stored. A throttled request is temporary, and
    writing it to a week-long cache would make one bad minute look permanent.
    """
    keepers = {sym: row for sym, row in cache.items() if not row.get("error")}
    try:
        with open(CACHE_PATH, "w") as f:
            json.dump(keepers, f, allow_nan=False, default=str)
    except (OSError, ValueError):
        pass  # a cache miss is recoverable; a crash here is not worth it


def grade_from_score(score_pct: float) -> str:
    """Convert a Buffett score percentage into a letter grade"""
    if score_pct >= 90:
        return "A+"
    elif score_pct >= 80:
        return "A"
    elif score_pct >= 70:
        return "B"
    elif score_pct >= 60:
        return "C"
    elif score_pct >= 50:
        return "D"
    return "F"


def buffett_score_color(score_pct: float) -> str:
    """Traffic-light color for a score, matching the dashboard gauge.

    Named distinctly because main() uses a local `score_color` string.
    """
    if score_pct >= 70:
        return "#00C853"
    elif score_pct >= 50:
        return "#FFC107"
    return "#FF5252"


def score_single_stock(symbol: str, price=None) -> dict:
    """Fetch one stock and reduce it to a single ranking row.

    Pure function with no Streamlit calls, so it is safe to run in a thread pool.
    """
    data = {}
    for attempt in range(3):
        try:
            data = get_stock_data(symbol, light=True, price=price)
        except Exception as e:
            data = {"success": False, "error": str(e)}
        if data.get("success"):
            break
        if attempt < 2:
            # Back off with jitter; a throttled window clears in seconds
            time.sleep(1.5 * (2 ** attempt) + random.uniform(0, 1.0))

    if not data.get("success"):
        return {"Symbol": symbol, "error": data.get("error", "No data")}

    ratios = calculate_buffett_ratios(data)
    passed, total = calculate_buffett_score(ratios)
    score_pct = (passed / total * 100) if total > 0 else 0

    # Banks and insurers don't report gross profit, SG&A, R&D, depreciation or
    # capex, so those criteria are unmeasurable and count as fails. Surface how
    # many could actually be evaluated so a low rating can be read correctly.
    measured = sum(
        1
        for category, metrics in BUFFETT_RATIOS.items()
        for key, info in metrics.items()
        if info["comparison"] != "info" and key in ratios.get(category, {})
    )

    info = data.get("info", {})
    income = ratios.get("income_statement", {})
    balance = ratios.get("balance_sheet", {})

    # Cash-to-debt is infinite for debt-free companies, which breaks sorting
    cash_to_debt = balance.get("cash_to_debt")
    if cash_to_debt == float('inf'):
        cash_to_debt = None

    def clean(value):
        """JSON can't hold NaN/inf, and the cache round-trips through JSON"""
        if value is None:
            return None
        try:
            value = float(value)
        except (TypeError, ValueError):
            return value
        return value if np.isfinite(value) else None

    return {
        "Symbol": symbol,
        "Company": info.get("longName") or universes.COMPANY_NAMES.get(symbol, symbol),
        "Sector": info.get("sector") or "N/A",
        "Country": info.get("country") or universes.COUNTRIES.get(symbol, "United States"),
        "Score": score_pct,
        "Passed": passed,
        "Total": total,
        "Measured": measured,
        "Grade": grade_from_score(score_pct),
        "Gross Margin": clean(income.get("gross_margin")),
        "Net Margin": clean(income.get("net_margin")),
        "EPS Growth": clean(income.get("eps_growth")),
        "ROE": clean(balance.get("roe")),
        "Debt/Equity": clean(balance.get("debt_to_equity")),
        "Cash/Debt": clean(cash_to_debt),
        "Price": clean(info.get("currentPrice", info.get("regularMarketPrice"))),
        "Market Cap": clean(info.get("marketCap")),
        "error": None,
        "_fetched_at": time.time(),
    }


def scan_universe(symbols: list, max_workers: int = 6) -> list:
    """Score every symbol in a list, reusing cached ratings where possible.

    Streamlit's session_state is only touched on the main thread; the worker
    threads only run score_single_stock(), which never calls Streamlit.
    """
    cache = st.session_state.setdefault("ratings_cache", load_disk_cache())
    todo = [s for s in symbols if s not in cache]

    # Failures stay out of the cache entirely so the next run retries them
    failures = {}

    if todo:
        started = time.time()
        progress = st.progress(0.0, text=f"Fetching quotes for {len(todo)} companies...")

        # One batched download for every price, instead of a call per company.
        # It's several chunks for a big universe, so report progress through it
        # rather than leaving the bar frozen at zero — the quote phase is the
        # slowest part of the wait before any company is rated.
        QUOTE_SHARE = 0.25

        def quote_progress(fraction):
            progress.progress(
                fraction * QUOTE_SHARE,
                text=f"Fetching quotes for {len(todo)} companies... {fraction * 100:.0f}%"
            )

        prices = fetch_prices_bulk(todo, on_progress=quote_progress)

        progress.progress(QUOTE_SHARE, text=f"Rating 0/{len(todo)} companies...")
        completed = 0
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = {
                executor.submit(score_single_stock, s, prices.get(s)): s
                for s in todo
            }
            for future in as_completed(futures):
                sym = futures[future]
                try:
                    row = future.result()
                except Exception as e:
                    row = {"Symbol": sym, "error": str(e)}

                if row.get("error"):
                    failures[sym] = row
                else:
                    cache[sym] = row

                completed += 1
                elapsed = time.time() - started
                remaining = (elapsed / completed) * (len(todo) - completed)
                eta = f"{remaining:.0f}s" if remaining < 90 else f"{remaining / 60:.0f} min"
                progress.progress(
                    QUOTE_SHARE + (1 - QUOTE_SHARE) * (completed / len(todo)),
                    text=f"Rating {completed}/{len(todo)} companies — about {eta} left ({sym})"
                )
        progress.empty()
        save_disk_cache(cache)

    return [
        cache.get(s) or failures.get(s) or {"Symbol": s, "error": "Not rated"}
        for s in symbols
    ]


def display_financial_statement(df: pd.DataFrame, title: str):
    """Display a financial statement DataFrame"""
    if df is None or df.empty:
        st.warning(f"No {title} data available")
        return
    
    # Format the DataFrame
    df_display = df.copy()
    
    # Convert column names to readable dates
    if isinstance(df_display.columns[0], (pd.Timestamp, datetime)):
        df_display.columns = [col.strftime('%Y-%m-%d') if hasattr(col, 'strftime') else str(col) for col in df_display.columns]
    
    # Format numbers
    def format_value(x):
        if pd.notna(x) and isinstance(x, (int, float)):
            if abs(x) >= 1e9:
                return f"${x/1e9:.2f}B"
            elif abs(x) >= 1e6:
                return f"${x/1e6:.2f}M"
            else:
                return f"${x:,.0f}"
        return x
    
    df_display = df_display.map(format_value)
    
    st.dataframe(df_display, use_container_width=True, height=400)


# ===== MAIN APPLICATION =====
def main():
    # Header
    st.markdown('<h1 class="main-header">🎩 Buffett Stock Ratings 📈</h1>', unsafe_allow_html=True)
    st.markdown(
        '<p class="sub-header">Judging the S&amp;P 500 by the gospel of a grumpy billionaire from Omaha 🥤🍔</p>',
        unsafe_allow_html=True
    )
    render_quote(quote_of_the_moment(), size="1.25rem")

    # Initialize session state
    for key in ('stock_data', 'current_symbol', 'quick_symbol'):
        if key not in st.session_state:
            st.session_state[key] = None
    if 'watchlist' not in st.session_state:
        st.session_state.watchlist = load_watchlist()
    if 'prefs' not in st.session_state:
        st.session_state.prefs = load_prefs()
    # Load saved ratings up front, otherwise the sidebar reports zero until a
    # scan happens to populate the session — even with hundreds cached on disk.
    if 'ratings_cache' not in st.session_state:
        st.session_state.ratings_cache = load_disk_cache()

    watchlist = st.session_state.watchlist

    # Sidebar
    with st.sidebar:
        st.markdown("### 🔎 Look Up a Company")

        symbol = st.text_input(
            "Ticker symbol",
            value="",
            placeholder="AAPL",
            help="Any Yahoo Finance ticker, e.g. AAPL, BRK-B, ASML"
        ).upper().strip()

        analyze_button = st.button("Rate this company", type="primary", use_container_width=True)

        st.markdown("---")
        st.markdown(f"### ⭐ My Watchlist ({len(watchlist)})")

        # A form so the box empties itself on submit. Assigning to the widget's
        # session state afterwards is not allowed once it has been created.
        with st.form("watchlist_add_form", clear_on_submit=True):
            add_raw = st.text_input(
                "Add tickers",
                placeholder="NVDA, COST, ASML",
                help="Comma-separated. They stay saved between launches."
            )
            submitted = st.form_submit_button("⭐ Add to watchlist",
                                              use_container_width=True)
        if submitted and add_raw.strip():
            with st.spinner("Checking tickers..."):
                good, bad = validate_tickers(
                    [t for t in re.split(r"[,\s]+", add_raw) if t]
                )
            if good:
                watchlist_add(good)
            # Carry the rejects across the rerun so we can offer a correction
            st.session_state.watchlist_rejects = bad
            st.rerun()

        rejects = st.session_state.get("watchlist_rejects") or {}
        for bad_symbol, suggestion in list(rejects.items()):
            if suggestion:
                st.warning(f"**{bad_symbol}** isn't a ticker. Did you mean **{suggestion}**?")
                fix_col, skip_col = st.columns(2)
                if fix_col.button(f"Use {suggestion}", key=f"fix_{bad_symbol}",
                                  use_container_width=True):
                    watchlist_add(suggestion)
                    rejects.pop(bad_symbol, None)
                    st.rerun()
                if skip_col.button("Add anyway", key=f"force_{bad_symbol}",
                                   use_container_width=True,
                                   help="Yahoo returned no price, but add it regardless"):
                    watchlist_add(bad_symbol)
                    rejects.pop(bad_symbol, None)
                    st.rerun()
            else:
                st.warning(f"**{bad_symbol}** returned no data from Yahoo.")
                if st.button("Add anyway", key=f"force_{bad_symbol}",
                             use_container_width=True):
                    watchlist_add(bad_symbol)
                    rejects.pop(bad_symbol, None)
                    st.rerun()

        if watchlist:
            # One row per ticker with its own remove button. A keyed multiselect
            # cannot be used here: Streamlit restores its stored value on rerun
            # and ignores a changed default, so every addition got reverted.
            st.caption("On your list")
            for entry in list(watchlist):
                name_col, drop_col = st.columns([3, 1])
                name_col.markdown(
                    f"<div style='padding-top:0.35rem;font-weight:600;'>{entry}</div>",
                    unsafe_allow_html=True
                )
                if drop_col.button("🗑", key=f"wl_drop_{entry}", help=f"Remove {entry}"):
                    watchlist_remove(entry)
                    st.rerun()

            open_on_watchlist = st.checkbox(
                "Open here by default",
                value=bool(st.session_state.prefs.get("default_to_watchlist")),
                help="Start on your watchlist instead of the preset lists"
            )
            if open_on_watchlist != bool(st.session_state.prefs.get("default_to_watchlist")):
                st.session_state.prefs["default_to_watchlist"] = open_on_watchlist
                save_prefs(st.session_state.prefs)
        else:
            st.caption("Star companies here or from the ratings table.")

        st.markdown("---")
        st.markdown("### 💾 Saved Ratings")
        cached = st.session_state.get("ratings_cache", {})
        st.caption(f"{len(cached)} companies rated and stored on disk")
        if st.button("Clear saved ratings", use_container_width=True):
            st.session_state.ratings_cache = {}
            try:
                os.remove(CACHE_PATH)
            except OSError:
                pass
            st.rerun()

        st.markdown("---")
        st.markdown("### 📖 The Doctrine")
        st.markdown("""
        Every company is judged against **15 commandments** covering margins,
        leverage, return on equity and capital intensity — the tell-tale signs
        of a moat wide enough to keep the barbarians out.

        Figures come from Yahoo Finance annual statements.
        """)

        st.markdown("---")
        st.markdown("### 🎩 Wisdom of the Oracle")
        render_quote(quote_of_the_moment(seed="sidebar"), size="0.95rem")
        st.caption(
            "This is a stock screen, not investment advice. "
            "The Oracle has not reviewed your portfolio and would probably "
            "tell you to buy an index fund anyway."
        )

    # Main content tabs — the ranked list is the primary view
    tab_rank, tab_detail = st.tabs(["🏆 Ratings", "🔎 Company Detail"])

    # A company picked from the ratings table opens here
    if st.session_state.quick_symbol:
        symbol = st.session_state.quick_symbol
        st.session_state.quick_symbol = None
        analyze_button = True

    # Only fetch on demand, so opening the app doesn't hit the network
    if analyze_button and symbol:
        with st.spinner(f"Fetching {symbol}..."):
            data = get_stock_data(symbol)
            if data["success"]:
                st.session_state.stock_data = data
                st.session_state.current_symbol = symbol
            else:
                st.session_state.stock_data = None
                st.session_state.current_symbol = None
                st.session_state.lookup_error = data.get("error", "Unknown error")

    # ===== COMPANY DETAIL =====
    with tab_detail:
        if st.session_state.get("lookup_error") and not st.session_state.stock_data:
            st.error(f"⚠️ {st.session_state.lookup_error}")
            st.session_state.lookup_error = None

        if st.session_state.stock_data:
            data = st.session_state.stock_data
            info = data.get("info", {})
            
            # Company header
            col1, col2, col3 = st.columns([2, 1, 1])
            with col1:
                company_name = info.get("longName", symbol)
                st.markdown(f"## {company_name} ({symbol})")
                sector = info.get("sector", "N/A")
                industry = info.get("industry", "N/A")
                st.markdown(f"**Sector:** {sector} | **Industry:** {industry}")

            with col2:
                current_price = info.get("currentPrice", info.get("regularMarketPrice", "N/A"))
                if isinstance(current_price, (int, float)):
                    st.metric("Current Price", f"${current_price:.2f}")
                else:
                    st.metric("Current Price", "N/A")
            
            with col3:
                market_cap = info.get("marketCap") or 0
                if market_cap >= 1e12:
                    st.metric("Market Cap", f"${market_cap/1e12:.2f}T")
                elif market_cap >= 1e9:
                    st.metric("Market Cap", f"${market_cap/1e9:.2f}B")
                elif market_cap:
                    st.metric("Market Cap", f"${market_cap/1e6:.2f}M")
                else:
                    st.metric("Market Cap", "N/A")

                detail_symbol = st.session_state.current_symbol or symbol
                if detail_symbol in watchlist:
                    if st.button("🗑 Remove from watchlist", use_container_width=True,
                                 key="detail_unstar"):
                        watchlist_remove(detail_symbol)
                        st.rerun()
                else:
                    if st.button("⭐ Add to watchlist", use_container_width=True,
                                 key="detail_star"):
                        watchlist_add(detail_symbol)
                        st.rerun()

            st.markdown("---")
            
            # Calculate ratios
            ratios = calculate_buffett_ratios(data)
            passed, total = calculate_buffett_score(ratios)
            
            # Buffett Score Summary
            st.markdown('<h3 class="section-header">🎯 Overall Rating</h3>', unsafe_allow_html=True)
            
            score_col1, score_col2, score_col3 = st.columns([1, 2, 1])
            
            with score_col2:
                score_pct = (passed / total * 100) if total > 0 else 0
                score_color = "#00C853" if score_pct >= 70 else ("#FFC107" if score_pct >= 50 else "#FF5252")
                
                # Create score gauge
                fig = go.Figure(go.Indicator(
                    mode="gauge+number",
                    value=score_pct,
                    number={'suffix': '%', 'font': {'size': 48, 'color': 'white'}},
                    title={'text': f"Criteria Passed: {passed}/{total}", 'font': {'size': 18, 'color': '#888'}},
                    gauge={
                        'axis': {'range': [0, 100], 'tickwidth': 1, 'tickcolor': '#888'},
                        'bar': {'color': score_color},
                        'bgcolor': 'rgba(255,255,255,0.1)',
                        'borderwidth': 2,
                        'bordercolor': '#333',
                        'steps': [
                            {'range': [0, 50], 'color': 'rgba(255, 82, 82, 0.2)'},
                            {'range': [50, 70], 'color': 'rgba(255, 193, 7, 0.2)'},
                            {'range': [70, 100], 'color': 'rgba(0, 200, 83, 0.2)'}
                        ],
                    }
                ))
                fig.update_layout(
                    height=300,
                    margin=dict(l=30, r=30, t=50, b=30),
                    paper_bgcolor='rgba(0,0,0,0)',
                    font={'color': 'white'}
                )
                st.plotly_chart(fig, use_container_width=True)
            
            # Interpretation
            if score_pct >= 70:
                st.success(f"🌟 **The Oracle approves.** {company_name} passes {passed} of {total} commandments — the profile of a wonderful business with a moat.")
            elif score_pct >= 50:
                st.warning(f"🤨 **The Oracle is unconvinced.** {company_name} passes {passed} of {total} — some strengths, some places to look harder.")
            else:
                st.error(f"🌊 **The tide is going out.** {company_name} passes only {passed} of {total} commandments.")

            render_quote(GRADE_QUIPS.get(grade_from_score(score_pct), quote_of_the_moment(seed=symbol)))

            st.markdown("---")
            
            # ===== INCOME STATEMENT SECTION =====
            st.markdown('<h3 class="section-header">📈 Income Statement Analysis</h3>', unsafe_allow_html=True)
            
            income_ratios = ratios.get("income_statement", {})
            
            # Display income statement ratios in a grid
            col1, col2 = st.columns(2)
            
            with col1:
                for i, (key, info) in enumerate(BUFFETT_RATIOS["income_statement"].items()):
                    if i % 2 == 0:
                        value = income_ratios.get(key)
                        display_ratio_card(
                            info["name"],
                            value,
                            info["rule"],
                            info["logic"],
                            info["comparison"],
                            info["threshold"]
                        )
            
            with col2:
                for i, (key, info) in enumerate(BUFFETT_RATIOS["income_statement"].items()):
                    if i % 2 == 1:
                        value = income_ratios.get(key)
                        display_ratio_card(
                            info["name"],
                            value,
                            info["rule"],
                            info["logic"],
                            info["comparison"],
                            info["threshold"]
                        )
            
            # Show raw income statement
            with st.expander("📄 View Full Income Statement"):
                display_financial_statement(data.get("income_stmt"), "Income Statement")
            
            st.markdown("---")
            
            # ===== BALANCE SHEET SECTION =====
            st.markdown('<h3 class="section-header">📊 Balance Sheet Analysis</h3>', unsafe_allow_html=True)
            
            balance_ratios = ratios.get("balance_sheet", {})
            
            col1, col2, col3 = st.columns(3)
            
            with col1:
                key = "debt_to_equity"
                info = BUFFETT_RATIOS["balance_sheet"][key]
                value = balance_ratios.get(key)
                display_ratio_card(
                    info["name"],
                    value,
                    info["rule"],
                    info["logic"],
                    info["comparison"],
                    info["threshold"],
                    is_percentage=False
                )
            
            with col2:
                key = "cash_to_debt"
                info = BUFFETT_RATIOS["balance_sheet"][key]
                value = balance_ratios.get(key)
                display_ratio_card(
                    info["name"],
                    value,
                    info["rule"],
                    info["logic"],
                    info["comparison"],
                    info["threshold"],
                    is_percentage=False
                )
            
            with col3:
                key = "retained_earnings_growth"
                info = BUFFETT_RATIOS["balance_sheet"][key]
                value = balance_ratios.get(key)
                display_ratio_card(
                    info["name"],
                    value,
                    info["rule"],
                    info["logic"],
                    info["comparison"],
                    info["threshold"]
                )
            
            # Second row for Preferred Stock and Treasury Stock
            col1, col2, col3 = st.columns(3)
            
            with col1:
                key = "preferred_stock_ratio"
                info = BUFFETT_RATIOS["balance_sheet"][key]
                value = balance_ratios.get(key)
                display_ratio_card(
                    info["name"],
                    value,
                    info["rule"],
                    info["logic"],
                    info["comparison"],
                    info["threshold"]
                )
            
            with col2:
                key = "treasury_stock_ratio"
                info = BUFFETT_RATIOS["balance_sheet"][key]
                value = balance_ratios.get(key)
                display_ratio_card(
                    info["name"],
                    value,
                    info["rule"],
                    info["logic"],
                    info["comparison"],
                    info["threshold"],
                    format_type="currency"
                )
            
            with col3:
                key = "roe"
                info = BUFFETT_RATIOS["balance_sheet"][key]
                value = balance_ratios.get(key)
                display_ratio_card(
                    info["name"],
                    value,
                    info["rule"],
                    info["logic"],
                    info["comparison"],
                    info["threshold"]
                )
            
            # Show raw balance sheet
            with st.expander("📄 View Full Balance Sheet"):
                display_financial_statement(data.get("balance_sheet"), "Balance Sheet")
            
            st.markdown("---")
            
            # ===== CASH FLOW SECTION =====
            st.markdown('<h3 class="section-header">💰 Cash Flow Analysis</h3>', unsafe_allow_html=True)
            
            cash_ratios = ratios.get("cash_flow", {})
            
            col1, col2, col3 = st.columns([1, 1, 1])
            
            with col2:
                key = "capex_margin"
                info = BUFFETT_RATIOS["cash_flow"][key]
                value = cash_ratios.get(key)
                display_ratio_card(
                    info["name"],
                    value,
                    info["rule"],
                    info["logic"],
                    info["comparison"],
                    info["threshold"]
                )
            
            # Show raw cash flow statement
            with st.expander("📄 View Full Cash Flow Statement"):
                display_financial_statement(data.get("cash_flow"), "Cash Flow Statement")
            
            st.markdown("---")
            
            # ===== STOCK PRICE CHART =====
            st.markdown('<h3 class="section-header">📈 Stock Price History</h3>', unsafe_allow_html=True)
            
            history = data.get("history")
            if history is not None and not history.empty:
                fig = go.Figure()
                fig.add_trace(go.Candlestick(
                    x=history.index,
                    open=history['Open'],
                    high=history['High'],
                    low=history['Low'],
                    close=history['Close'],
                    name='Price'
                ))
                fig.update_layout(
                    title=f'{symbol} Stock Price (2 Years)',
                    yaxis_title='Price ($)',
                    xaxis_title='Date',
                    template='plotly_dark',
                    height=500,
                    xaxis_rangeslider_visible=False
                )
                st.plotly_chart(fig, use_container_width=True)
            
        else:
            st.markdown("""
            <div style="text-align: center; padding: 2.5rem 1rem 1rem 1rem;">
                <h2 style="color: #D4AF37;">🎩 Summon The Oracle's Verdict</h2>
                <p style="font-size: 1.1rem; color: #888;">
                    Enter a ticker in the sidebar, or pick a company from the
                    <strong>Ratings</strong> tab, to see every commandment it keeps and breaks.
                </p>
            </div>
            """, unsafe_allow_html=True)
            render_quote(quote_of_the_moment(), size="1.1rem")

    # ===== TAB: TOP STOCKS RANKING =====
    with tab_rank:
        # Watchlist first — it's the personal list, so it leads the page
        ratings_cache = st.session_state.setdefault("ratings_cache", {})
        unrated = render_watchlist_panel(
            watchlist, ratings_cache, st.session_state.get("watchlist_failed", set())
        )
        if watchlist:
            w1, w2 = st.columns([1, 3])
            with w1:
                # Always offer the button. Hiding it whenever everything happened
                # to be cached made the feature look broken.
                if unrated:
                    label, refresh_all = f"⭐ Rate my {len(unrated)} unrated", False
                else:
                    label, refresh_all = "🔄 Re-rate my watchlist", True
                if st.button(label, use_container_width=True, key="watchlist_rate"):
                    if refresh_all:
                        for sym in watchlist:
                            ratings_cache.pop(sym, None)
                    st.session_state.watchlist_scan = True
                    st.rerun()
            with w2:
                if unrated:
                    st.caption(
                        f"{len(unrated)} of your {len(watchlist)} aren't rated yet — "
                        "anything outside the lists you've already run."
                    )
                else:
                    st.caption("All of your watchlist is rated. Re-rate to pull fresh figures.")

            if st.session_state.pop("watchlist_scan", False):
                results = scan_universe(list(watchlist))
                st.session_state.watchlist_failed = {
                    r["Symbol"] for r in results if r.get("error")
                }
                st.rerun()
            st.markdown("---")

        st.markdown('<h3 class="section-header">🏆 The Rankings</h3>', unsafe_allow_html=True)
        # Two-step picker: a category, then the list within it. Beats one
        # sixteen-item dropdown mixing sectors, presets and the watchlist.
        POPULAR = {
            "US Mega Caps (50)": universes.MEGA_CAPS,
            "Dow 30": universes.DOW_30,
            f"Global Large Caps ({len(universes.GLOBAL_SYMBOLS)})": universes.GLOBAL_SYMBOLS,
        }
        SECTOR_LISTS = {
            f"{sector} ({len(universes.sector_symbols(sector))})": universes.sector_symbols(sector)
            for sector in universes.SP500_SECTORS
        }

        # The whole index leads — it's the headline list and the one people come
        # for. Everything else is a narrowing of it.
        SP500_LABEL = f"🌎 All S&P 500 ({len(universes.SP500_SYMBOLS)})"
        categories = [SP500_LABEL, "🏢 By sector", "🔥 Popular lists",
                      "⭐ Watchlist", "✏️ Custom"]
        default_category = 0
        if watchlist and st.session_state.prefs.get("default_to_watchlist"):
            default_category = categories.index("⭐ Watchlist")

        ctrl1, ctrl2 = st.columns([3, 1])
        with ctrl1:
            category = st.radio(
                "Companies to rate",
                categories,
                index=default_category,
                horizontal=True,
                key="universe_category",
            )
        with ctrl2:
            st.markdown("<br>", unsafe_allow_html=True)
            refresh = st.button("🔄 Refresh data", use_container_width=True,
                                help="Discard saved ratings and re-fetch")

        if refresh:
            st.session_state.ratings_cache = {}
            try:
                os.remove(CACHE_PATH)
            except OSError:
                pass

        universe_name = category
        if category == SP500_LABEL:
            symbols = universes.SP500_SYMBOLS
            universe_name = f"S&P 500 ({len(symbols)})"
        elif category == "🏢 By sector":
            choice = st.selectbox("Which S&P 500 sector", list(SECTOR_LISTS.keys()),
                                  key="sector_pick")
            symbols, universe_name = SECTOR_LISTS[choice], choice
        elif category == "🔥 Popular lists":
            choice = st.selectbox("Which list", list(POPULAR.keys()), key="popular_pick")
            symbols, universe_name = POPULAR[choice], choice
        elif category == "⭐ Watchlist":
            symbols = list(watchlist)
            universe_name = "My Watchlist"
            if not symbols:
                st.info(
                    "Your watchlist is empty. Add tickers in the sidebar, or star "
                    "companies straight from a ratings table."
                )
        else:
            custom_input = st.text_input(
                "Tickers (comma-separated)",
                value="AAPL, MSFT, GOOGL, KO, JNJ",
                help="e.g. AAPL, MSFT, BRK-B"
            )
            symbols = [s.strip().upper() for s in re.split(r"[,\s]+", custom_input) if s.strip()]
            universe_name = "Custom list"

        cached = st.session_state.get("ratings_cache", {})
        to_fetch = len([s for s in symbols if s not in cached])
        if to_fetch:
            # Measured at ~0.16s per company across 6 workers with bulk quotes
            est_seconds = 6 + to_fetch * 0.16
            eta = f"{est_seconds:.0f}s" if est_seconds < 60 else f"{est_seconds / 60:.0f} min"
            st.caption(
                f"{len(symbols)} companies — {to_fetch} still to rate "
                f"(about {eta}, then saved for a week)"
            )
        else:
            st.caption(f"{len(symbols)} companies — all rated already")

        if st.button("📊 Show ratings", type="primary", key="run_screen"):
            st.session_state.ranking_run = True

        # Streamlit leaves the previous render on screen while a long script is
        # still running, so the landing content lives in a slot we can clear the
        # moment a scan starts — otherwise the quote wall hangs around under the
        # progress bar for the whole scan.
        landing = st.empty()

        if st.session_state.get("ranking_run") and symbols:
            landing.empty()
            results = scan_universe(symbols)

            failed = [r for r in results if r.get("error")]
            rows = [r for r in results if not r.get("error")]

            if not rows:
                st.error(
                    "Yahoo Finance is rate-limiting this machine. Wait a minute, "
                    "then press **Show ratings** again — failures aren't cached, so "
                    "it retries from scratch. Smaller universes recover faster."
                )
            else:
                df = pd.DataFrame(rows).sort_values("Score", ascending=False).reset_index(drop=True)
                df.insert(0, "Rank", range(1, len(df) + 1))

                # ----- Summary metrics -----
                m1, m2, m3, m4 = st.columns(4)
                with m1:
                    st.metric("Companies Rated", len(df))
                with m2:
                    st.metric("Average Rating", f"{df['Score'].mean():.1f}%")
                with m3:
                    st.metric("Grade B or better", int((df["Score"] >= 70).sum()))
                with m4:
                    best = df.iloc[0]
                    st.metric("Top Rated", best["Symbol"], f"{best['Score']:.0f}%")

                st.markdown("---")

                # ----- Views: one click for the cuts people actually want -----
                VIEWS = [
                    "🏆 Everything",
                    "💎 A+ only",
                    "🥇 A and up",
                    "📈 Top 25",
                    "🏅 Best per sector",
                    "⭐ My watchlist",
                    "🌊 The naked swimmers",
                ]
                view = st.radio("View", VIEWS, horizontal=True, key="results_view")

                countries = sorted([c for c in df["Country"].unique() if c and c != "N/A"])

                with st.expander("🔎 More filters"):
                    ff1, ff2 = st.columns(2)
                    with ff1:
                        min_score = st.slider("Minimum rating %", 0, 100, 0, step=5)
                        sectors = sorted([s for s in df["Sector"].unique() if s and s != "N/A"])
                        chosen_sectors = st.multiselect("Sector", sectors, default=[])
                    with ff2:
                        chosen_countries = (
                            st.multiselect("Country", countries, default=[])
                            if len(countries) > 1 else []
                        )
                        only_scoreable = st.checkbox(
                            "Only companies scoreable on all 15",
                            value=False,
                            help="Excludes banks and insurers, whose statements can't "
                                 "support 6 of the criteria"
                        )

                filtered = df[df["Score"] >= min_score]
                if chosen_sectors:
                    filtered = filtered[filtered["Sector"].isin(chosen_sectors)]
                if chosen_countries:
                    filtered = filtered[filtered["Country"].isin(chosen_countries)]
                if only_scoreable and "Measured" in filtered.columns:
                    filtered = filtered[filtered["Measured"] >= 15]

                # Views apply on top of the filters
                if view == "💎 A+ only":
                    filtered = filtered[filtered["Score"] >= 90]
                elif view == "🥇 A and up":
                    filtered = filtered[filtered["Score"] >= 80]
                elif view == "📈 Top 25":
                    filtered = filtered.head(25)
                elif view == "🏅 Best per sector":
                    filtered = filtered.sort_values("Score", ascending=False) \
                                       .groupby("Sector", as_index=False).head(1)
                elif view == "⭐ My watchlist":
                    filtered = filtered[filtered["Symbol"].isin(watchlist)]
                elif view == "🌊 The naked swimmers":
                    filtered = filtered[filtered["Score"] < 50].sort_values("Score")

                if filtered.empty:
                    if view == "⭐ My watchlist":
                        st.warning(
                            "None of your watchlist is in this list. Switch the picker "
                            "above to **⭐ Watchlist** to rate them."
                        )
                    else:
                        st.warning("No companies match that view.")
                else:
                    # ----- Ranked bar chart -----
                    chart_df = filtered.head(20).iloc[::-1]
                    fig = go.Figure(go.Bar(
                        x=chart_df["Score"],
                        y=chart_df["Symbol"],
                        orientation="h",
                        marker_color=[buffett_score_color(s) for s in chart_df["Score"]],
                        text=[f"{s:.0f}%" for s in chart_df["Score"]],
                        textposition="outside",
                        hovertemplate="<b>%{y}</b><br>Score: %{x:.0f}%<extra></extra>",
                    ))
                    fig.update_layout(
                        height=max(300, 26 * len(chart_df)),
                        margin=dict(l=10, r=40, t=30, b=10),
                        paper_bgcolor="rgba(0,0,0,0)",
                        plot_bgcolor="rgba(0,0,0,0)",
                        font={"color": "#888"},
                        xaxis=dict(range=[0, 105], title="Rating %", gridcolor="rgba(255,255,255,0.1)"),
                        yaxis=dict(title=""),
                    )
                    st.plotly_chart(fig, use_container_width=True)

                    # ----- Ranked table -----
                    st.markdown(
                        f'<h4 class="section-header">📋 The Full Ledger '
                        f'<span style="color:#666;font-size:1rem;font-weight:400;">'
                        f'— all {len(filtered)} shown</span></h4>',
                        unsafe_allow_html=True
                    )

                    cols = ["Rank", "Symbol", "Company", "Sector"]
                    if len(countries) > 1:
                        cols.append("Country")
                    cols += ["Grade", "Score", "Gross Margin", "Net Margin", "ROE",
                             "Debt/Equity", "EPS Growth", "Price", "Market Cap"]

                    table = filtered[cols].copy()
                    table.insert(
                        cols.index("Score") + 1,
                        "Criteria",
                        filtered["Passed"].astype(str) + "/" + filtered["Total"].astype(str)
                    )
                    table.insert(
                        cols.index("Score") + 2,
                        "Measurable",
                        filtered.get("Measured", pd.Series(dtype="float64"))
                    )

                    # Medals for the podium, so the top of the list reads at a glance
                    medals = {1: "🥇", 2: "🥈", 3: "🥉"}
                    table["Rank"] = [
                        f"{medals.get(r, '')} {r}".strip() for r in table["Rank"]
                    ]
                    table["Grade"] = [
                        f"{'🟢' if g in ('A+', 'A') else '🟡' if g in ('B', 'C') else '🔴'} {g}"
                        for g in table["Grade"]
                    ]

                    # A star column so watchlist members stand out in any view
                    table.insert(
                        2, "★",
                        ["⭐" if s in watchlist else "" for s in filtered["Symbol"]]
                    )

                    # Ratios are stored as decimals (0.462) — show them as percentages
                    for col in ["Gross Margin", "Net Margin", "ROE", "EPS Growth"]:
                        table[col] = pd.to_numeric(table[col], errors="coerce") * 100
                    table["Market Cap"] = pd.to_numeric(table["Market Cap"], errors="coerce") / 1e9
                    table = table.rename(columns={"Market Cap": "Mkt Cap ($B)"})

                    column_config = {
                        "Rank": st.column_config.TextColumn("#", width="small"),
                        "★": st.column_config.TextColumn("★", width="small",
                                                         help="On your watchlist"),
                        "Symbol": st.column_config.TextColumn("Ticker", width="small"),
                        "Company": st.column_config.TextColumn("Company", width="medium"),
                        "Sector": st.column_config.TextColumn("Sector", width="medium"),
                        "Grade": st.column_config.TextColumn("Grade", width="small"),
                        "Score": st.column_config.ProgressColumn(
                            "Rating",
                            help="Percentage of the 15 commandments passed",
                            format="%.0f%%",
                            min_value=0,
                            max_value=100,
                        ),
                        "Criteria": st.column_config.TextColumn("Passed", width="small"),
                        "Measurable": st.column_config.NumberColumn(
                            "Scoreable",
                            help=("How many of the 15 criteria this company's statements "
                                  "actually support. Banks and insurers don't report gross "
                                  "profit, SG&A, R&D, depreciation or capex, so those count "
                                  "as fails and cap their rating."),
                            format="%d/15",
                            width="small",
                        ),
                        "Gross Margin": st.column_config.NumberColumn("Gross %", format="%.1f%%"),
                        "Net Margin": st.column_config.NumberColumn("Net %", format="%.1f%%"),
                        "ROE": st.column_config.NumberColumn("ROE %", format="%.1f%%"),
                        "EPS Growth": st.column_config.NumberColumn("EPS Δ%", format="%.1f%%"),
                        "Debt/Equity": st.column_config.NumberColumn("D/E", format="%.2f"),
                        "Price": st.column_config.NumberColumn("Price", format="$%.2f"),
                        "Mkt Cap ($B)": st.column_config.NumberColumn("Mkt Cap", format="$%.1fB"),
                    }

                    # Pinning keeps the ticker visible while scrolling sideways;
                    # older Streamlit builds don't support it, so degrade quietly.
                    try:
                        column_config["Symbol"] = st.column_config.TextColumn(
                            "Ticker", width="small", pinned=True
                        )
                    except TypeError:
                        pass

                    # Tall enough to show ~20 rows at once, and it scrolls for the rest
                    st.dataframe(
                        table,
                        use_container_width=True,
                        hide_index=True,
                        height=min(760, 45 + 35 * len(table)),
                        column_config=column_config,
                    )

                    st.caption(
                        f"Showing all {len(filtered)} companies — the table scrolls. "
                        "Click any column header to re-sort. Percentages are on a 0–100 "
                        "scale. Where **Scoreable** is below 15 the missing criteria count "
                        "as fails, which is why banks and insurers rate low."
                    )

                    # ----- Drill into a company, or star it -----
                    d1, d2, d3 = st.columns([2, 1, 1])
                    with d1:
                        pick = st.selectbox(
                            "Pick a company",
                            filtered["Symbol"].tolist(),
                            key="rank_drill"
                        )
                    with d2:
                        st.markdown("<br>", unsafe_allow_html=True)
                        if st.button("🔎 Show detail", use_container_width=True):
                            st.session_state.quick_symbol = pick
                            st.rerun()
                    with d3:
                        st.markdown("<br>", unsafe_allow_html=True)
                        if pick in watchlist:
                            if st.button("🗑 Unstar", use_container_width=True):
                                watchlist_remove(pick)
                                st.rerun()
                        else:
                            if st.button("⭐ Add to watchlist", use_container_width=True):
                                watchlist_add(pick)
                                st.rerun()

                    b1, b2 = st.columns(2)
                    with b1:
                        safe_name = re.sub(r"[^a-z0-9]+", "_", universe_name.lower()).strip("_")
                        st.download_button(
                            "⬇️ Download ratings as CSV",
                            data=filtered.to_csv(index=False).encode("utf-8"),
                            file_name=f"stock_ratings_{safe_name}.csv",
                            mime="text/csv",
                            use_container_width=True,
                        )
                    with b2:
                        shown = filtered["Symbol"].tolist()
                        new_ones = [s for s in shown if s not in watchlist]
                        if st.button(
                            f"⭐ Star all {len(new_ones)} shown",
                            use_container_width=True,
                            disabled=not new_ones,
                            help="Adds everything in the current view to your watchlist"
                        ):
                            watchlist_add(shown)
                            st.rerun()

            if failed:
                with st.expander(f"⚠️ {len(failed)} company/companies could not be rated"):
                    for f in failed:
                        st.markdown(f"- **{f['Symbol']}**: {f['error']}")
        elif not st.session_state.get("ranking_run"):
            with landing.container():
                st.info("👆 Choose your victims above, then hit **Show ratings**.")

                st.markdown(
                    '<h4 class="section-header">🎩 While You Decide, The Oracle Speaks</h4>',
                    unsafe_allow_html=True
                )

                # A rotating wall of wisdom, two columns of it
                wall = random.sample(BUFFETT_QUOTES, 6)
                left, right = st.columns(2)
                for i, saying in enumerate(wall):
                    with (left if i % 2 == 0 else right):
                        render_quote(saying, size="1rem")

                st.markdown(
                    """
                    <div style="text-align:center; padding:1.5rem 0 0.5rem 0; color:#666;
                                font-size:0.9rem;">
                        🍔 Powered by cheeseburgers, Cherry Coke and 60 years of compounding 🥤
                    </div>
                    """,
                    unsafe_allow_html=True
                )



if __name__ == "__main__":
    main()