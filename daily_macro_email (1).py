"""
Daily Macro Dashboard - Email Script
=====================================
Sends a morning HTML email with:
  - Mortgage Rates (MND scrape → Freddie Mac fallback)
  - 10Y & 2Y Treasury Yields
  - S&P 500, HD, LOW stock prices
  - Macro indicators: CPI, GDP, Retail Sales, Consumer Confidence

All rate/yield metrics show: Current | Yesterday | Last Year | Change (bps or %)
Equity metrics show: Current | Yesterday | Last Year | Change (pts & %)

SETUP INSTRUCTIONS:
  1. pip install yfinance fredapi requests beautifulsoup4 lxml
  2. Get a free FRED API key at: https://fred.stlouisfed.org/docs/api/api_key.html
  3. Fill in your Gmail address and App Password (not your regular password)
     - To create Gmail App Password: myaccount.google.com → Security → 2-Step Verification → App passwords
  4. Fill in RECIPIENT_EMAIL
  5. Run once manually to test, then schedule via Windows Task Scheduler
"""

import smtplib
import traceback
from datetime import datetime, timedelta
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

import requests
import yfinance as yf
from bs4 import BeautifulSoup
from fredapi import Fred

# ─────────────────────────────────────────────
#  CONFIGURATION — fill these in
# ─────────────────────────────────────────────
FRED_API_KEY    = "YOUR_FRED_API_KEY_HERE"
GMAIL_ADDRESS   = "your.email@gmail.com"
GMAIL_APP_PASS  = "xxxx xxxx xxxx xxxx"   # Gmail App Password (16 chars with spaces)
RECIPIENT_EMAIL = "your.email@gmail.com"  # Where to send the dashboard
# ─────────────────────────────────────────────


fred = Fred(api_key=FRED_API_KEY)

TODAY      = datetime.today()
YESTERDAY  = TODAY - timedelta(days=1)
LAST_YEAR  = TODAY - timedelta(days=365)

# ── Helpers ──────────────────────────────────

def bps(current, prior):
    """Basis points change between two rate/yield values."""
    if current is None or prior is None:
        return None
    return round((current - prior) * 100, 1)

def pct_chg(current, prior):
    """Percent change between two price values."""
    if current is None or prior is None:
        return None
    return round((current - prior) / prior * 100, 2)

def fmt_rate(val):
    return f"{val:.2f}%" if val is not None else "N/A"

def fmt_price(val):
    return f"${val:,.2f}" if val is not None else "N/A"

def fmt_bps(val):
    if val is None:
        return "N/A"
    sign = "+" if val > 0 else ""
    return f"{sign}{val:.1f} bps"

def fmt_pct(val):
    if val is None:
        return "N/A"
    sign = "+" if val > 0 else ""
    return f"{sign}{val:.2f}%"

def color_for(val, invert=False):
    """Green for positive, red for negative."""
    if val is None:
        return "#888888"
    positive = val > 0
    if invert:
        positive = not positive
    return "#16a34a" if positive else "#dc2626"

def get_fred_latest(series_id, start=None):
    """Get the most recent value for a FRED series."""
    try:
        start = start or (TODAY - timedelta(days=400))
        data = fred.get_series(series_id, observation_start=start)
        data = data.dropna()
        if data.empty:
            return None, None
        return float(data.iloc[-1]), data.index[-1].date()
    except Exception:
        return None, None

def get_fred_value_near(series_id, target_date):
    """Get the closest available value to a target date."""
    try:
        start = target_date - timedelta(days=60)
        end   = target_date + timedelta(days=5)
        data  = fred.get_series(series_id, observation_start=start, observation_end=end)
        data  = data.dropna()
        if data.empty:
            return None
        return float(data.iloc[-1])
    except Exception:
        return None

def get_yf_close(ticker, date):
    """Get closing price for a ticker on or before a given date."""
    try:
        start = date - timedelta(days=5)
        end   = date + timedelta(days=1)
        df = yf.download(ticker, start=start, end=end, progress=False, auto_adjust=True)
        if df.empty:
            return None
        return float(df["Close"].iloc[-1])
    except Exception:
        return None

# ── Data Fetchers ─────────────────────────────

def get_treasury_yields():
    """10Y and 2Y Treasury yields from FRED (DGS10, DGS2)."""
    results = {}
    for label, series in [("10Y", "DGS10"), ("2Y", "DGS2")]:
        curr, _ = get_fred_latest(series)
        prev     = get_fred_value_near(series, YESTERDAY)
        yr_ago   = get_fred_value_near(series, LAST_YEAR)
        results[label] = {
            "current":   curr,
            "yesterday": prev,
            "last_year": yr_ago,
            "chg_1d":    bps(curr, prev),
            "chg_1y":    bps(curr, yr_ago),
        }
    # Spread
    t10 = results["10Y"]["current"]
    t2  = results["2Y"]["current"]
    results["Spread"] = {
        "current":   round(t10 - t2, 2) if t10 and t2 else None,
        "yesterday": None,
        "last_year": None,
        "chg_1d":    None,
        "chg_1y":    None,
    }
    try:
        p10 = results["10Y"]["yesterday"]
        p2  = results["2Y"]["yesterday"]
        results["Spread"]["yesterday"] = round(p10 - p2, 2) if p10 and p2 else None
        y10 = results["10Y"]["last_year"]
        y2  = results["2Y"]["last_year"]
        results["Spread"]["last_year"] = round(y10 - y2, 2) if y10 and y2 else None
        results["Spread"]["chg_1d"] = bps(results["Spread"]["current"], results["Spread"]["yesterday"])
        results["Spread"]["chg_1y"] = bps(results["Spread"]["current"], results["Spread"]["last_year"])
    except Exception:
        pass
    return results

def get_mortgage_rates():
    """Freddie Mac 30Y rate (MORTGAGE30US) with MND scrape attempt."""
    # Try MND scrape first
    mnd_rate = None
    try:
        headers = {"User-Agent": "Mozilla/5.0"}
        resp = requests.get("https://www.mortgagenewsdaily.com/mortgage-rates/30-year-fixed", headers=headers, timeout=8)
        soup = BeautifulSoup(resp.text, "lxml")
        # MND shows the rate prominently — look for the rate value
        rate_tag = soup.find("span", class_="rateTblRateValue")
        if rate_tag:
            mnd_rate = float(rate_tag.text.strip().replace("%", ""))
    except Exception:
        pass

    # Freddie Mac (weekly, FRED series MORTGAGE30US)
    fm_curr, fm_date = get_fred_latest("MORTGAGE30US")
    fm_prev = get_fred_value_near("MORTGAGE30US", fm_date - timedelta(weeks=1)) if fm_date else None
    fm_yr   = get_fred_value_near("MORTGAGE30US", LAST_YEAR)

    return {
        "mnd": mnd_rate,
        "freddie_current":   fm_curr,
        "freddie_yesterday": fm_prev,
        "freddie_last_year": fm_yr,
        "freddie_chg_1w":    bps(fm_curr, fm_prev),
        "freddie_chg_1y":    bps(fm_curr, fm_yr),
        "freddie_date":      fm_date,
    }

def get_equities():
    """S&P 500 (^GSPC), HD, LOW prices."""
    results = {}
    tickers = {"S&P 500": "^GSPC", "HD": "HD", "LOW": "LOW"}
    for label, ticker in tickers.items():
        curr = get_yf_close(ticker, TODAY)
        prev = get_yf_close(ticker, YESTERDAY)
        yr   = get_yf_close(ticker, LAST_YEAR)
        results[label] = {
            "current":   curr,
            "yesterday": prev,
            "last_year": yr,
            "chg_1d_pts": round(curr - prev, 2) if curr and prev else None,
            "chg_1d_pct": pct_chg(curr, prev),
            "chg_1y_pts": round(curr - yr, 2) if curr and yr else None,
            "chg_1y_pct": pct_chg(curr, yr),
        }
    return results

def get_macro_indicators():
    """CPI, GDP, Retail Sales, Consumer Confidence from FRED."""
    indicators = {
        "CPI (Headline YoY %)": "CPIAUCSL",
        "Core CPI (YoY %)":     "CPILFESL",
        "GDP Growth (%)":       "A191RL1Q225SBEA",
        "Retail Sales MoM (%)": "RSAFS",
        "Consumer Confidence":  "UMCSENT",
    }
    results = {}
    for label, series in indicators.items():
        curr, date = get_fred_latest(series)
        prev       = None
        # For CPI/Retail Sales: get prior month release
        try:
            start = (date - timedelta(days=120)) if date else (TODAY - timedelta(days=120))
            data  = fred.get_series(series, observation_start=start)
            data  = data.dropna()
            if len(data) >= 2:
                prev = float(data.iloc[-2])
        except Exception:
            pass
        yr_ago = get_fred_value_near(series, LAST_YEAR)

        # CPI: compute YoY % change
        if "CPI" in label and curr and yr_ago:
            yoy = round((curr - yr_ago) / yr_ago * 100, 2)
            yoy_prev = None
            if prev and yr_ago:
                yr_ago_prev = get_fred_value_near(series, LAST_YEAR - timedelta(days=30))
                if yr_ago_prev:
                    yoy_prev = round((prev - yr_ago_prev) / yr_ago_prev * 100, 2)
            results[label] = {
                "current":  yoy,
                "prior":    yoy_prev,
                "date":     date,
                "is_pct":   True,
                "unit":     "%",
            }
        elif "Retail Sales" in label and curr and prev:
            mom = round((curr - prev) / prev * 100, 2)
            results[label] = {
                "current": mom,
                "prior":   None,
                "date":    date,
                "is_pct":  True,
                "unit":    "% MoM",
            }
        else:
            results[label] = {
                "current": curr,
                "prior":   prev,
                "date":    date,
                "is_pct":  "%" in label,
                "unit":    "index" if "Confidence" in label else "%",
            }
    return results

# ── HTML Builder ──────────────────────────────

STYLE = """
<style>
  body { font-family: -apple-system, Arial, sans-serif; background: #f1f5f9; margin: 0; padding: 0; }
  .wrapper { max-width: 680px; margin: 0 auto; padding: 24px 16px; }
  .header { background: #1e3a5f; color: white; padding: 20px 24px; border-radius: 10px 10px 0 0; }
  .header h1 { margin: 0; font-size: 20px; font-weight: 700; letter-spacing: 0.5px; }
  .header p  { margin: 4px 0 0; font-size: 12px; color: #94a3b8; }
  .card { background: white; border-radius: 0 0 10px 10px; margin-bottom: 20px; overflow: hidden; box-shadow: 0 1px 4px rgba(0,0,0,0.08); }
  .section-title { background: #f8fafc; color: #334155; font-size: 11px; font-weight: 700;
    text-transform: uppercase; letter-spacing: 1px; padding: 10px 16px; border-bottom: 1px solid #e2e8f0; }
  table { width: 100%; border-collapse: collapse; font-size: 13px; }
  th { background: #f8fafc; color: #64748b; font-size: 11px; font-weight: 600;
    text-transform: uppercase; padding: 8px 12px; text-align: right; border-bottom: 1px solid #e2e8f0; }
  th:first-child { text-align: left; }
  td { padding: 9px 12px; text-align: right; border-bottom: 1px solid #f1f5f9; color: #1e293b; }
  td:first-child { text-align: left; font-weight: 600; color: #1e3a5f; }
  tr:last-child td { border-bottom: none; }
  tr:hover td { background: #f8fafc; }
  .pos { color: #16a34a; font-weight: 600; }
  .neg { color: #dc2626; font-weight: 600; }
  .neu { color: #64748b; }
  .macro-grid { display: flex; flex-wrap: wrap; padding: 12px; gap: 10px; }
  .macro-card { flex: 1 1 calc(50% - 10px); background: #f8fafc; border-radius: 8px;
    padding: 12px 14px; border: 1px solid #e2e8f0; min-width: 140px; }
  .macro-label { font-size: 10px; color: #64748b; font-weight: 700; text-transform: uppercase;
    letter-spacing: 0.5px; margin-bottom: 4px; }
  .macro-value { font-size: 22px; font-weight: 700; color: #1e3a5f; }
  .macro-sub { font-size: 11px; color: #94a3b8; margin-top: 3px; }
  .footer { text-align: center; font-size: 11px; color: #94a3b8; padding: 12px; }
  .tag-mnd  { background: #dbeafe; color: #1d4ed8; font-size: 10px; padding: 1px 6px;
    border-radius: 99px; font-weight: 600; margin-left: 6px; }
  .tag-fm   { background: #fef3c7; color: #92400e; font-size: 10px; padding: 1px 6px;
    border-radius: 99px; font-weight: 600; margin-left: 6px; }
</style>
"""

def chg_class(val):
    if val is None: return "neu"
    return "pos" if val > 0 else ("neg" if val < 0 else "neu")

def chg_class_inv(val):
    """Inverted: rate increases are red for bond-friendly context."""
    if val is None: return "neu"
    return "neg" if val > 0 else ("pos" if val < 0 else "neu")

def build_html(treasuries, mortgage, equities, macro):
    date_str = TODAY.strftime("%A, %B %d, %Y")
    html = f"""
<!DOCTYPE html><html><head><meta charset="UTF-8">{STYLE}</head><body>
<div class="wrapper">
  <div class="header">
    <h1>📊 Daily Macro Dashboard</h1>
    <p>{date_str} &nbsp;·&nbsp; Home Depot FP&A | Long-Range Planning</p>
  </div>
  <div class="card">
"""

    # ── Rates & Yields ──
    html += '<div class="section-title">Rates &amp; Yields</div>'
    html += '<table><tr><th>Instrument</th><th>Current</th><th>Prior</th><th>1Y Ago</th><th>Δ 1D</th><th>Δ 1Y</th></tr>'

    # MND / Freddie Mac mortgage
    if mortgage["mnd"] is not None:
        mnd_label = '30Y Mortgage <span class="tag-mnd">MND</span>'
        mnd_chg_1d = bps(mortgage["mnd"], mortgage["freddie_yesterday"])
        mnd_chg_1y = bps(mortgage["mnd"], mortgage["freddie_last_year"])
        html += f"""<tr>
          <td>{mnd_label}</td>
          <td>{fmt_rate(mortgage["mnd"])}</td>
          <td>{fmt_rate(mortgage["freddie_yesterday"])}</td>
          <td>{fmt_rate(mortgage["freddie_last_year"])}</td>
          <td class="{chg_class_inv(mnd_chg_1d)}">{fmt_bps(mnd_chg_1d)}</td>
          <td class="{chg_class_inv(mnd_chg_1y)}">{fmt_bps(mnd_chg_1y)}</td>
        </tr>"""
    else:
        fm_label = '30Y Mortgage <span class="tag-fm">Freddie Mac</span>'
        html += f"""<tr>
          <td>{fm_label}</td>
          <td>{fmt_rate(mortgage["freddie_current"])}</td>
          <td>{fmt_rate(mortgage["freddie_yesterday"])}</td>
          <td>{fmt_rate(mortgage["freddie_last_year"])}</td>
          <td class="{chg_class_inv(mortgage["freddie_chg_1w"])}">{fmt_bps(mortgage["freddie_chg_1w"])} <span style="font-size:10px;color:#94a3b8">(WoW)</span></td>
          <td class="{chg_class_inv(mortgage["freddie_chg_1y"])}">{fmt_bps(mortgage["freddie_chg_1y"])}</td>
        </tr>"""

    # Treasuries
    for label in ["10Y", "2Y", "Spread"]:
        t = treasuries[label]
        html += f"""<tr>
          <td>{label} Treasury</td>
          <td>{fmt_rate(t["current"])}</td>
          <td>{fmt_rate(t["yesterday"])}</td>
          <td>{fmt_rate(t["last_year"])}</td>
          <td class="{chg_class_inv(t["chg_1d"])}">{fmt_bps(t["chg_1d"])}</td>
          <td class="{chg_class_inv(t["chg_1y"])}">{fmt_bps(t["chg_1y"])}</td>
        </tr>"""

    html += "</table>"

    # ── Equities ──
    html += '<div class="section-title">Equities</div>'
    html += '<table><tr><th>Ticker</th><th>Current</th><th>Prior Close</th><th>1Y Ago</th><th>Δ 1D</th><th>Δ 1Y</th></tr>'
    for label, data in equities.items():
        d1 = data["chg_1d_pct"]
        d1y = data["chg_1y_pct"]
        d1_str = f'{fmt_pct(d1)} ({fmt_price(data["chg_1d_pts"])})' if d1 is not None else "N/A"
        d1y_str = f'{fmt_pct(d1y)} ({fmt_price(data["chg_1y_pts"])})' if d1y is not None else "N/A"
        html += f"""<tr>
          <td>{label}</td>
          <td>{fmt_price(data["current"])}</td>
          <td>{fmt_price(data["yesterday"])}</td>
          <td>{fmt_price(data["last_year"])}</td>
          <td class="{chg_class(d1)}">{d1_str}</td>
          <td class="{chg_class(d1y)}">{d1y_str}</td>
        </tr>"""
    html += "</table>"

    # ── Macro Indicators ──
    html += '<div class="section-title">Macro Indicators (Latest Release)</div>'
    html += '<div class="macro-grid">'
    for label, data in macro.items():
        val = data["current"]
        prior = data["prior"]
        date_lbl = data["date"].strftime("%b %Y") if data.get("date") else ""
        unit = data.get("unit", "")
        val_str = f"{val:.2f}{unit}" if val is not None else "N/A"
        prior_str = f"Prior: {prior:.2f}{unit}" if prior is not None else ""
        html += f"""
        <div class="macro-card">
          <div class="macro-label">{label}</div>
          <div class="macro-value">{val_str}</div>
          <div class="macro-sub">{prior_str} &nbsp; {date_lbl}</div>
        </div>"""
    html += "</div>"

    # Footer
    html += f"""
  </div>
  <div class="footer">
    Generated {TODAY.strftime("%Y-%m-%d %H:%M")} ET &nbsp;·&nbsp;
    Sources: FRED, Yahoo Finance, MND / Freddie Mac
  </div>
</div>
</body></html>"""
    return html

# ── Email Sender ──────────────────────────────

def send_email(html_body):
    subject = f"📊 Daily Macro Dashboard — {TODAY.strftime('%b %d, %Y')}"
    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"]    = GMAIL_ADDRESS
    msg["To"]      = RECIPIENT_EMAIL
    msg.attach(MIMEText(html_body, "html"))
    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
        server.login(GMAIL_ADDRESS, GMAIL_APP_PASS)
        server.sendmail(GMAIL_ADDRESS, RECIPIENT_EMAIL, msg.as_string())
    print(f"✅ Email sent to {RECIPIENT_EMAIL}")

# ── Main ──────────────────────────────────────

def main():
    print(f"🔄 Fetching data for {TODAY.strftime('%Y-%m-%d')}...")
    try:
        print("  → Treasury yields...")
        treasuries = get_treasury_yields()
        print("  → Mortgage rates...")
        mortgage   = get_mortgage_rates()
        print("  → Equities...")
        equities   = get_equities()
        print("  → Macro indicators...")
        macro      = get_macro_indicators()
        print("  → Building email...")
        html       = build_html(treasuries, mortgage, equities, macro)
        send_email(html)
    except Exception as e:
        print(f"❌ Error: {e}")
        traceback.print_exc()

if __name__ == "__main__":
    main()
