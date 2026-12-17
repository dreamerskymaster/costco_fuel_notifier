import os
import asyncio
import html as html_lib
import urllib.parse
from datetime import datetime, timezone, timedelta
try:
    from zoneinfo import ZoneInfo
    ET = ZoneInfo("America/New_York")
except Exception:
    ET = timezone(timedelta(hours=-4))
import sys
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
import requests
import gspread
import re

import fuel_db
import gas_cadence
import gas_dashboard
import fuel_perks
import gas_snapshot
import price_predictor
import us_fuel_forecast
import email_thread  # shared threading + rate-change gating
import gas_region

# --- CONFIGURATION ---
# The watched area is a switch (gas_region.py, GAS_REGION): "ct_ny" (default since 2026-12-04: Costco gas near
# Norwalk / Milford CT and nearby NY) or "nj" (the Norwalk -> Jersey City corridor with Northern NJ discounters).
REGION = gas_region.get()
ZIP_CODES = REGION["zip_codes"]
ZIP_META = REGION["zip_meta"]
# Brands worth a line of their own: Costco (4% Citi) and the two chains whose phone-number deals the repo can't see.
HIGHLIGHT_BRANDS = ("7-eleven", "speedway")
DEALS_NOTE = "Check the 7-Eleven (7Rewards) / Speedy Rewards app for your personal deals."


def _deals_note() -> str:
    """The deals line plus any dated brand perk starting within a week (e.g. Shell +15c on the 20th)."""
    heads_up = fuel_perks.upcoming_notes(datetime.now(ET).date())
    return DEALS_NOTE + ("".join(" " + h for h in heads_up) if heads_up else "")

JERSEY_CITY_DEST = "850 Westside Ave, Jersey City, NJ"
NORWALK_ORIGIN = "Norwalk, CT"

# --- VEHICLE PROFILE ---
VEHICLE_NAME = "Volkswagen Passat (2013 SE)"
TANK_CAPACITY_GAL = 18.5  # 18.5 US Gal (70 L)
REC_TYRE_PSI = "34 PSI (Normal) / 38 PSI (Loaded Highway)"
HWY_MPG = 31.0
COMMUTE_ONE_WAY_MI = 60.0

# Non-toll Google Maps & Waze Deep Links
ROUTE_NON_TOLL_FRIDAY = (
    "https://www.google.com/maps/dir/?api=1"
    f"&origin={urllib.parse.quote_plus(NORWALK_ORIGIN)}"
    f"&destination={urllib.parse.quote_plus(JERSEY_CITY_DEST)}"
    "&travelmode=driving&avoid=tolls"
)
ROUTE_NON_TOLL_SUNDAY = (
    "https://www.google.com/maps/dir/?api=1"
    f"&origin={urllib.parse.quote_plus(JERSEY_CITY_DEST)}"
    f"&destination={urllib.parse.quote_plus(NORWALK_ORIGIN)}"
    "&travelmode=driving&avoid=tolls"
)

# Pulling credentials from Environment Variables (GitHub Secrets)
SENDER_EMAIL = (os.environ.get("SENDER_EMAIL") or "").strip()
SENDER_PASSWORD = (os.environ.get("SENDER_PASSWORD") or "").strip()
RECEIVER_EMAIL = (os.environ.get("RECEIVER_EMAIL") or "").strip() or SENDER_EMAIL


raw_smtp_server = (os.environ.get("SMTP_SERVER") or "").strip()
SMTP_SERVER = raw_smtp_server if raw_smtp_server else "smtp.gmail.com"

raw_smtp_port = (os.environ.get("SMTP_PORT") or "").strip()
SMTP_PORT = int(raw_smtp_port) if raw_smtp_port.isdigit() else 587

SHEET_NAME = os.environ.get("SHEET_NAME", "Fuel Trends")
SHEET_URL = os.environ.get("SHEET_URL")
SHEET_ID = os.environ.get("SHEET_ID")
SERVICE_ACCOUNT_FILE = "service_account.json"

LOCATION_QUERY_PRICES = (
    "query LocationBySearchTerm($brandId: Int, $cursor: String, $fuel: Int, $lat: Float, $lng: Float, $maxAge: Int, $search: String) { "
    "locationBySearchTerm(lat: $lat, lng: $lng, search: $search) { "
    "stations(brandId: $brandId cursor: $cursor fuel: $fuel lat: $lat lng: $lng maxAge: $maxAge) { "
    "results { address { line1 } id name prices { cash { nickname postedTime price } credit { nickname postedTime price } fuelProduct longName } priceUnit currency id latitude longitude } "
    "} trends { areaName country today todayLow trend } } }"
)


def get_card_optimization(station_name, listed_price, day=None):
    """
    Calculates the best credit card and net discounted price based on user's card portfolio:
    1. Costco Gas:
       - Citi Costco Anywhere Visa: 4% cash back (Costco fuel pumps ONLY accept Visa).
       - Amex & Mastercard: NOT accepted at US Costco fuel pumps.
    2. Standalone Gas Stations (Mobil, Shell, CITGO, Speedway, 7-Eleven, Cumberland Farms, Global, BP, Exxon, Lukoil, QuickChek):
       - Citi Costco Anywhere Visa: 4% cash back (Primary, up to $7,000/yr).
       - Amex Blue Cash Preferred: 3% cash back on U.S. gas (Secondary, no cap; its 6% is U.S. supermarkets only).
    3. Supermarket / Superstore Gas Pumps (Stop & Shop, Kroger, Sam's Club, BJ's, Walmart):
       - Excluded from 4% Citi and 3% Amex bonus categories by issuer MCC rules. Earns base 1%.
    """
    name_lower = station_name.lower()
    
    is_costco = "costco" in name_lower
    is_grocery_superstore = any(brand in name_lower for brand in ["stop & shop", "stop and shop", "kroger", "sam's", "sams", "bj's", "bjs", "walmart", "target", "shoprite", "giant"])
    
    if is_costco:
        card_name = "Citi Costco (4%)"
        reward_pct = "4%"
        discount_rate = 0.04
        card_note = "Visa Only"
    elif is_grocery_superstore:
        card_name = "Base Rate (1%)"
        reward_pct = "1%"
        discount_rate = 0.01
        card_note = "Supermarket Gas Excluded from 4%/3%"
    else:
        card_name = "Citi 4% / Amex 3%"
        reward_pct = "4%"
        discount_rate = 0.04
        card_note = "Standalone Gas Station"
        
    # Brand perks (Shell Fuel Rewards, bp + Prime, ...) come off the pump price first; the card pays back a
    # percentage of what is actually charged. See fuel_perks.py.
    day = day or datetime.now(ET).date()
    perk_cents = fuel_perks.cents_off(station_name, day)
    net_price = round(max(listed_price - perk_cents / 100.0, 0.0) * (1 - discount_rate), 2)
    formatted_net = f"${net_price:.2f}"
    
    return {
        "perk_cents": perk_cents,
        "perk_note": fuel_perks.note_for(station_name, day),
        "best_card": card_name,
        "reward_pct": reward_pct,
        "discount_rate": discount_rate,
        "net_price": net_price,
        "formatted_net_price": formatted_net,
        "card_note": card_note
    }


def get_commute_mode() -> str:
    """
    Determines current commute context based on US Eastern time or explicit override:
    - Friday afternoon (12:00 PM - 7:00 PM): FRIDAY_DEPARTURE (Norwalk -> Jersey City)
    - Sunday afternoon/evening (12:00 PM - 8:00 PM): SUNDAY_RETURN (Jersey City -> Norwalk)
    - Otherwise: REGULAR
    """
    env_mode = (os.environ.get("COMMUTE_MODE") or "").strip().lower()
    if gas_region.name() == "ct_ny":   # no NJ trips: one Friday fill-up check, no Sunday alert
        if env_mode in ["friday", "friday_fillup", "friday_departure"]:
            return "FRIDAY_FILLUP"
        now_et = datetime.now(ET)
        return "FRIDAY_FILLUP" if now_et.weekday() == 4 and 12 <= now_et.hour < 19 else "REGULAR"
    if env_mode in ["friday", "friday_departure"]:
        return "FRIDAY_DEPARTURE"
    if env_mode in ["sunday", "sunday_return"]:
        return "SUNDAY_RETURN"

    now_et = datetime.now(ET)
    weekday = now_et.weekday()  # Monday is 0, Friday is 4, Sunday is 6
    hour = now_et.hour

    if weekday == 4 and 12 <= hour < 19:
        return "FRIDAY_DEPARTURE"
    if weekday == 6 and 12 <= hour < 20:
        return "SUNDAY_RETURN"

    return "REGULAR"


def _post_graphql(session, payload, headers, tries=2):
    """GasBuddy sometimes stalls on one ZIP (2 of 11 timed out from the Mac, Oct 2026); one retry recovers it."""
    for attempt in range(tries):
        try:
            return session.post("https://www.gasbuddy.com/graphql", json=payload, headers=headers, timeout=15)
        except requests.Timeout:
            if attempt == tries - 1:
                raise


async def fetch_gas_prices():
    """
    Fetches regular gas prices across the Norwalk -> Jersey City corridor via GasBuddy GraphQL API.
    """
    session = requests.Session()
    headers = {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    }

    csrf_token = ""
    try:
        resp = session.get("https://www.gasbuddy.com/home", headers=headers, timeout=10)
        found = re.search(r"window\.gbcsrf\s*=\s*([\"])((?:\\\1|(?:(?!\1).))*)\1", resp.text)
        if found:
            csrf_token = found.group(2)
        else:  # a Cloudflare challenge looks like this: 403, cf-mitigated=challenge, no token
            print(f"Warning: no CSRF token on /home (HTTP {resp.status_code}, "
                  f"cf-mitigated={resp.headers.get('cf-mitigated')})")
    except Exception as e:
        print(f"Warning: Could not extract CSRF token: {e}")

    gql_headers = {
        "Content-Type": "application/json",
        "User-Agent": headers["User-Agent"],
        "apollo-require-preflight": "true",
        "Origin": "https://www.gasbuddy.com",
        "Referer": "https://www.gasbuddy.com/home",
        "gbcsrf": csrf_token
    }

    stations_data = []
    for zip_code in ZIP_CODES:
        meta = ZIP_META.get(zip_code, {"city": "Unknown", "state": "", "label": zip_code})
        try:
            payload = {
                "operationName": "LocationBySearchTerm",
                "variables": {"maxAge": 0, "search": zip_code},
                "query": LOCATION_QUERY_PRICES
            }
            r = _post_graphql(session, payload, gql_headers)
            if r.status_code == 200:
                res = r.json().get("data", {}).get("locationBySearchTerm", {}).get("stations", {}).get("results", [])
                for station in res:
                    name = station.get("name") or (station.get("address") or {}).get("line1", "Unknown Station")
                    prices = station.get("prices", [])
                    reg_gas = next((p for p in prices if p.get("fuelProduct") == "regular_gas"), None)
                    if not reg_gas:
                        continue
                    price_info = reg_gas.get("credit") or reg_gas.get("cash") or {}
                    price = price_info.get("price")
                    if not price or price <= 0:
                        continue
                    formatted_price = f"${price:.2f}"
                    last_updated_str = price_info.get("postedTime")
                    is_stale = False
                    readable_time = "Unknown"
                    if last_updated_str:
                        try:
                            updated_time = datetime.fromisoformat(last_updated_str.replace("Z", "+00:00"))
                            readable_time = updated_time.astimezone().strftime("%b %d, %I:%M %p")
                            if datetime.now(timezone.utc) - updated_time > timedelta(hours=12):
                                is_stale = True
                        except Exception:
                            pass
                    
                    search_query = urllib.parse.quote_plus(f"{name} {zip_code}")
                    waze_link = f"https://waze.com/ul?q={search_query}&navigate=yes"
                    maps_link = f"https://www.google.com/maps/search/?api=1&query={search_query}"
                    
                    card_opt = get_card_optimization(name, price)
                    
                    stations_data.append({
                        "name": name,
                        "zip": zip_code,
                        "city": meta["city"],
                        "state": meta["state"],
                        "area_label": meta["label"],
                        "distance": station.get("distance", "N/A"),
                        "price": price,
                        "formatted_price": formatted_price,
                        "best_card": card_opt["best_card"],
                        "net_price": card_opt["net_price"],
                        "formatted_net_price": card_opt["formatted_net_price"],
                        "card_note": card_opt["card_note"],
                        "perk_cents": card_opt["perk_cents"],
                        "perk_note": card_opt["perk_note"],
                        "stale": is_stale,
                        "last_updated": readable_time,
                        "waze_link": waze_link,
                        "maps_link": maps_link,
                    })
            else:
                print(f"GasBuddy answered HTTP {r.status_code} for {zip_code} "
                      f"(cf-mitigated={r.headers.get('cf-mitigated')}): {r.text[:120]!r}")
        except Exception as e:
            print(f"Failed fetching data for {zip_code}: {e}")

    unique_stations = {s["name"] + "_" + s["zip"] + "_" + str(s["price"]): s for s in stations_data}.values()
    sorted_stations = sorted(list(unique_stations), key=lambda x: x["net_price"])
    return sorted_stations


def log_to_sheets(stations):
    """
    Logs the lowest fuel price of the day to Google Sheets if it has changed since the last check.
    """
    if not stations:
        return False
        
    best = stations[0]
    today_str = datetime.now().strftime("%Y-%m-%d")
    row = [
        today_str, 
        best["name"], 
        best["zip"], 
        best["formatted_price"]
    ]

    try:
        gc = gspread.service_account(filename=SERVICE_ACCOUNT_FILE)
        
        sheet = None
        if SHEET_URL:
            sheet = gc.open_by_url(SHEET_URL).sheet1
        elif SHEET_ID:
            sheet = gc.open_by_key(SHEET_ID).sheet1
        else:
            sheet = gc.open(SHEET_NAME).sheet1
        
        all_rows = sheet.get_all_values()
        
        if len(all_rows) > 1:
            last_row = all_rows[-1]
            last_date = last_row[0] if len(last_row) > 0 else ""
            last_name = last_row[1] if len(last_row) > 1 else ""
            last_price = last_row[3] if len(last_row) > 3 else ""
            
            if last_date == today_str and last_price == best["formatted_price"] and last_name == best["name"]:
                print(f"Price unchanged ({best['formatted_price']} at {best['name']}). Skipping sheet append.")
                return False

        sheet.append_row(row)
        print("Successfully logged new price to Google Sheets.")
        return True
    except gspread.exceptions.SpreadsheetNotFound:
        print(f"Error: Google Sheet '{SHEET_NAME}' not found via Drive search. If shared, provide SHEET_URL or SHEET_ID.")
        return True
    except Exception as e:
        err_msg = e.__cause__ if hasattr(e, "__cause__") and e.__cause__ else e
        print(f"Could not write to Google Sheets: {err_msg}")
        return True


def _headline(mode: str, decision=None) -> tuple[str, str | None]:
    """One line saying why this email exists, plus an optional route link."""
    if mode == "FRIDAY_FILLUP":
        return "Friday fill-up check: Costco gas near you first.", None
    if mode == "FRIDAY_DEPARTURE":
        return "Friday departure: fill up in NJ, not CT. Toll-free route:", ROUTE_NON_TOLL_FRIDAY
    if mode == "SUNDAY_RETURN":
        return "Sunday return: top off in NJ before crossing back. Toll-minimised route:", ROUTE_NON_TOLL_SUNDAY
    if decision is not None and decision.reason == "low":
        return f"New low: {decision.note}.", None
    where = "corridor" if gas_region.name() == "nj" else "CT/NY"
    if decision is not None and decision.reason == "force":
        return f"Manual run: {where} prices right now.", None
    return f"{where[0].upper()}{where[1:]} prices right now.", None


def _cheapest(stations, pred):
    found = [s for s in stations if pred(s)]
    return min(found, key=lambda s: s["net_price"]) if found else None


def _brand_line(stations) -> str:
    """Cheapest listed 7-Eleven and Speedway, so Ajith knows where to open the rewards app."""
    parts = []
    for brand in HIGHLIGHT_BRANDS:
        s = _cheapest(stations, lambda s: brand in s["name"].lower())
        if s:
            parts.append(f"{s['name']} {s['formatted_price']} ({s['area_label']})")
    return ("Deal chains: " + "; ".join(parts) + ".") if parts else ""


def _ct_ny_lines(stations) -> tuple[str, list[str]]:
    """CT/NY mode: the best Costco fill, one line of every Costco price, the 7-Eleven/Speedway line and the deals note."""
    costco_zips = {z for z, _ in REGION["costcos"]}
    costcos = [s for s in stations if "costco" in s["name"].lower() and s["zip"] in costco_zips]
    best_costco = min(costcos, key=lambda s: s["net_price"]) if costcos else None
    other = _cheapest(stations, lambda s: "costco" not in s["name"].lower())
    if best_costco:
        best = (f"Best Costco: {best_costco['area_label']}: {best_costco['formatted_net_price']} net "
                f"with {best_costco['best_card']}")
        if other:
            best += f"; best non-Costco {other['formatted_net_price']} ({other['name']}, {other['area_label']})."
        else:
            best += "."
    else:
        cheapest = stations[0]
        best = (f"No current Costco price; cheapest is {cheapest['name']}, {cheapest['area_label']}: "
                f"{cheapest['formatted_net_price']} net.")
    by_zip = {}
    for s in costcos:
        if s["zip"] not in by_zip or s["net_price"] < by_zip[s["zip"]]["net_price"]:
            by_zip[s["zip"]] = s
    costco_line = "Costco: " + " · ".join(
        f"{where} {by_zip[z]['formatted_price']}" if z in by_zip else f"{where} n/a"
        for z, where in REGION["costcos"]) + " (listed)."
    return best, [costco_line, *[x for x in (_brand_line(stations),) if x], _deals_note()]



def _record_line(outlook=None, learned=None) -> str:
    """The one footer line: each model's own record, under fifteen words."""
    parts = []
    if outlook is not None:
        wf = outlook.wf
        parts.append(f"weekly call right {wf.hit_rate:.0%} vs {wf.base_hit_rate:.0%}"
                     if getattr(outlook, "direction_ok", True) else "weekly call has no edge")
    if learned is not None:
        parts.append(price_predictor.record_phrase(learned))
    return ("Model: " + "; ".join(parts) + ".") if parts else ""


def build_email_content(stations, mode: str, outlook=None, prediction_lines=None, decision=None, learned=None):
    """Plain text and HTML for the digest: why, best fill, outlook, top 5 stations, model record.

    Route steps, card rules and model methodology live in AGENTS.md / ARCHITECTURE.md,
    not in the email (Ajith, Dec 2026: "reduce the amount of explanation").
    """
    ct_stations = [s for s in stations if s["state"] == "CT"]
    nj_stations = [s for s in stations if s["state"] == "NJ"]
    lowest_ct = min(ct_stations, key=lambda x: x["net_price"]) if ct_stations else None
    lowest_nj = min(nj_stations, key=lambda x: x["net_price"]) if nj_stations else None
    tank_savings = 0.0
    if lowest_ct and lowest_nj:
        tank_savings = round((lowest_ct["net_price"] - lowest_nj["net_price"]) * TANK_CAPACITY_GAL, 2)

    if mode == "FRIDAY_DEPARTURE":
        subject = f"⛽ Friday Commute: Norwalk → Jersey City (100% Toll-Free Route + Save ~${tank_savings:.0f} in NJ!)"
    elif mode == "SUNDAY_RETURN":
        subject = "⛽ Sunday Return Alert: Fill Up in NJ & Toll-Minimized Route to Norwalk!"
    else:
        subject = f"⛽ Fuel Digest: Norwalk ↔ Jersey City Corridor ({VEHICLE_NAME})"

    headline, route = _headline(mode, decision)
    ct_ny = gas_region.name() == "ct_ny"
    if ct_ny:
        best, extra_lines = _ct_ny_lines(stations)
        subject = (f"⛽ Friday Fill-up: Costco & CT/NY gas ({VEHICLE_NAME})" if mode == "FRIDAY_FILLUP"
                   else f"⛽ Fuel Digest: {REGION['name']} ({VEHICLE_NAME})")
    elif lowest_nj:
        best = (f"Best fill: {lowest_nj['name']}, {lowest_nj['area_label']}: {lowest_nj['formatted_net_price']} net "
                f"with {lowest_nj['best_card']}")
        best += (f"; best CT {lowest_ct['formatted_net_price']}; saves ${tank_savings:.2f} a tank."
                 if lowest_ct else "; no current CT price.")
    else:
        best = "Best fill: no current NJ price."
    if not ct_ny:
        extra_lines = [_brand_line(stations), _deals_note()]
        extra_lines = [x for x in extra_lines if x]
    outlook_lines = []
    if outlook is not None:
        outlook_lines.append(us_fuel_forecast.next_week_line(outlook))
    outlook_lines += list(prediction_lines or [])
    record = _record_line(outlook, learned)
    top = stations[:5]

    # ---- plain text
    text = [headline + (f" {route}" if route else ""), best, *extra_lines, *outlook_lines, "", "Top 5 (net of card reward):"]
    for i, s in enumerate(top, 1):
        perk = f" + {s['perk_note']}" if s.get("perk_note") else ""
        text.append(f"{i}. {s['name']}, {s['area_label']}: {s['formatted_net_price']} net "
                    f"(listed {s['formatted_price']}, {s['best_card']}{perk}) {s['maps_link']}")
    if record:
        text += ["", record]
    text_summary = "\n".join(text) + "\n"

    # ---- HTML (the gb-* classes let site/index.html turn each row into a card on phones)
    esc = html_lib.escape
    route_html = (f' <a href="{route}" style="color:#0284c7;font-weight:700;">Open in Maps</a>' if route else "")
    rows = "".join(f"""
        <tr class="gb-row" style="border-bottom:1px solid #e2e8f0;">
          <td class="gb-name" style="padding:8px 8px 8px 18px;font-weight:600;color:#0f172a;font-size:13px;">{esc(s['name'])}<br>
            <span style="font-size:11px;color:#64748b;font-weight:normal;">{s['state']} · {esc(s['area_label'])}</span></td>
          <td class="gb-listed" style="padding:8px;color:#94a3b8;text-decoration:line-through;font-size:12px;white-space:nowrap;">{s['formatted_price']}</td>
          <td class="gb-card" style="padding:8px;font-size:12px;color:#0284c7;">{esc(s['best_card'])}{('<br><span style="font-size:10px;color:#b45309;">' + esc(s['perk_note']) + '</span>') if s.get('perk_note') else ''}</td>
          <td class="gb-net" style="padding:8px;white-space:nowrap;color:#15803d;font-weight:700;font-size:15px;">{s['formatted_net_price']}</td>
          <td class="gb-nav" style="padding:8px 18px 8px 8px;text-align:right;white-space:nowrap;"><a href="{s['maps_link']}" style="background-color:#0284c7;color:#ffffff;padding:5px 9px;text-decoration:none;border-radius:5px;font-weight:bold;display:inline-block;font-size:11px;">Maps</a></td>
        </tr>""" for s in top)
    para = "margin:0 0 6px 0;"
    outlook_html = "".join(f"<p style='{para}'>{esc(line)}</p>" for line in [*extra_lines, *outlook_lines])
    html_content = f"""<!DOCTYPE html>
<html>
  <head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
  </head>
  <body style="font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;color:#334155;margin:0;padding:12px;background-color:#f8fafc;">
    <div style="max-width:600px;margin:0 auto;background:#ffffff;border-radius:12px;border:1px solid #e2e8f0;overflow:hidden;">
      <div style="background:#0369a1;padding:12px 18px;color:#ffffff;font-size:15px;font-weight:800;">⛽ Fuel Digest · {esc(REGION['name'])}</div>
      <div style="padding:14px 18px;font-size:13px;line-height:1.5;">
        <p style="{para}font-weight:700;color:#0f172a;">{esc(headline)}{route_html}</p>
        <p style="{para}">{esc(best)}</p>
        {outlook_html}
      </div>
      <table class="gb-table" style="width:100%;border-collapse:collapse;text-align:left;">
        <tbody>{rows}
        </tbody>
      </table>
      <div style="padding:10px 18px;background-color:#f8fafc;border-top:1px solid #e2e8f0;font-size:11px;color:#64748b;">{esc(record)}</div>
    </div>
  </body>
</html>"""

    return subject, text_summary, html_content


def send_email_smtp(subject, text_content, html_content):
    """
    Sends email via standard SMTP over TLS with daily thread chaining.

    Same-day emails are grouped into a single Gmail/IMAP thread by setting
    ``In-Reply-To`` and ``References`` headers pointing to the first email's
    Message-ID, which is persisted in ``data/thread_state.json``.
    """
    if not SENDER_EMAIL or not SENDER_PASSWORD:
        print("SMTP Error: SENDER_EMAIL or SENDER_PASSWORD not configured.")
        return False

    recipient = RECEIVER_EMAIL or SENDER_EMAIL
    if not recipient:
        print("SMTP Error: No recipient email specified.")
        return False

    # Determine thread position for today and generate a new Message-ID.
    thread_headers = email_thread.get_thread_headers("gas")
    mid = email_thread.mark_sent("gas")

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = SENDER_EMAIL
    msg["To"] = recipient
    msg["Message-ID"] = mid
    for header_name, header_value in thread_headers.items():
        msg[header_name] = header_value
    msg.attach(MIMEText(text_content, "plain"))
    msg.attach(MIMEText(html_content, "html"))

    try:
        print(f"Connecting to SMTP server {SMTP_SERVER}:{SMTP_PORT}...")
        server = smtplib.SMTP(SMTP_SERVER, SMTP_PORT, timeout=15)
        server.starttls()
        server.login(SENDER_EMAIL, SENDER_PASSWORD)
        server.sendmail(SENDER_EMAIL, recipient, msg.as_string())
        server.quit()
        thread_note = "(new thread)" if not thread_headers else "(threaded reply)"
        print(f"Digest email sent successfully via SMTP to {recipient} {thread_note}.")
        return True
    except Exception as e:
        print(f"Failed to send email via SMTP: {e}")
        return False


PRICE_LOG_TAB = "Price Log"
PRICE_LOG_HEADER = [
    "Checked (ET)", "Day", "Mode", "Cheapest overall", "ZIP", "Listed $/gal", "Net $/gal",
    "Cheapest NJ", "NJ listed", "NJ net", "Cheapest CT", "CT listed", "CT net",
    "Costco Bayonne", "Costco Teterboro", "NJ saving vs CT /gal", "Emailed",
]


def _open_spreadsheet(gc):
    if SHEET_URL:
        return gc.open_by_url(SHEET_URL)
    if SHEET_ID:
        return gc.open_by_key(SHEET_ID)
    return gc.open(SHEET_NAME)


def log_prediction(row: dict) -> None:
    """Append a graded prediction to the 'Predictions' tab (created on first use)."""
    try:
        book = _open_spreadsheet(gspread.service_account(filename=SERVICE_ACCOUNT_FILE))
        try:
            tab = book.worksheet("Predictions")
        except gspread.exceptions.WorksheetNotFound:
            tab = book.add_worksheet(title="Predictions", rows=1000, cols=len(price_predictor.FIELDS))
            tab.append_row(price_predictor.FIELDS)
        tab.append_row([row[k] for k in price_predictor.FIELDS], value_input_option="USER_ENTERED")
    except Exception as e:
        print(f"Could not write to 'Predictions' tab: {e.__cause__ or e}")


def log_price_run(stations, mode: str, emailed: str) -> bool:
    """Append one row per run to the 'Price Log' tab (created on first use), emailed or not."""
    def cheapest(pred):
        found = [s for s in stations if pred(s)]
        return min(found, key=lambda s: s["net_price"]) if found else None

    def listed(s):
        return round(s["price"], 3) if s else ""

    best = stations[0]
    nj = cheapest(lambda s: s["state"] == "NJ")
    ct = cheapest(lambda s: s["state"] == "CT")
    bayonne = cheapest(lambda s: s["zip"] == "07002" and "costco" in s["name"].lower())
    teterboro = cheapest(lambda s: s["zip"] == "07608" and "costco" in s["name"].lower())
    now = datetime.now(ET)
    row = [
        now.strftime("%Y-%m-%d %H:%M"), now.strftime("%a"), mode,
        best["name"], best["zip"], listed(best), best["net_price"],
        nj["name"] if nj else "", listed(nj), nj["net_price"] if nj else "",
        ct["name"] if ct else "", listed(ct), ct["net_price"] if ct else "",
        listed(bayonne), listed(teterboro),
        round(ct["net_price"] - nj["net_price"], 3) if nj and ct else "",
        emailed or "no",
    ]
    fuel_db.log_price_run(row)  # Supabase dual-write (non-fatal, no-op without SUPABASE_FUEL_DB_URL)
    try:
        book = _open_spreadsheet(gspread.service_account(filename=SERVICE_ACCOUNT_FILE))
        try:
            tab = book.worksheet(PRICE_LOG_TAB)
        except gspread.exceptions.WorksheetNotFound:
            tab = book.add_worksheet(title=PRICE_LOG_TAB, rows=1000, cols=len(PRICE_LOG_HEADER))
            tab.append_row(PRICE_LOG_HEADER)
        tab.append_row(row, value_input_option="USER_ENTERED")
        print(f"Logged run to '{PRICE_LOG_TAB}' tab.")
        return True
    except Exception as e:
        print(f"Could not write to '{PRICE_LOG_TAB}' tab: {e.__cause__ or e}")
        return False


async def main():
    """Fetch prices every run, log them, and email only when gas_cadence says so.

    Emails: one Friday departure and one Sunday return alert per weekend; on weekdays
    only a new 90-day Norwalk low (FORCE_EMAIL=true overrides).

    With GAS_SNAPSHOT set (the CI default since GasBuddy turned away GitHub's runners),
    prices come from the file the Mac pushed instead of a live fetch.
    """
    snapshot_path = os.environ.get("GAS_SNAPSHOT")
    if snapshot_path:
        snap = gas_snapshot.load(snapshot_path)
        hours = gas_snapshot.age_hours(snap)
        if hours > gas_snapshot.MAX_AGE_H:
            print(f"Gas snapshot {snapshot_path} is {hours:.1f} h old (limit {gas_snapshot.MAX_AGE_H} h); "
                  f"the Mac hasn't pushed fresh prices. Nothing logged or sent.")
            return 1
        stations = snap["stations"]
        fetched_at = datetime.fromisoformat(snap["fetched_at"])
        print(f"Using {len(stations)} station prices the Mac fetched {hours * 60:.0f} min ago.")
    else:
        print(f"Fetching gas prices for region {gas_region.name()} ({len(ZIP_CODES)} ZIPs)...")
        stations = await fetch_gas_prices()
        fetched_at = datetime.now(timezone.utc)
    if not stations:
        print("No stations found.")
        return 1
    in_area = [s for s in stations if s.get("zip") in ZIP_CODES]
    if len(in_area) < len(stations):
        print(f"Ignoring {len(stations) - len(in_area)} stations outside region {gas_region.name()} "
              f"(an older snapshot, until the PC's next fetch).")
    if not in_area:
        print(f"No stations in region {gas_region.name()} yet; waiting for the PC's next fetch. Nothing logged or sent.")
        return 0
    stations = in_area
    # Re-apply brand perks from THIS repo so a snapshot made by an older fetcher still gets them.
    fuel_perks.refresh_stations(stations, fetched_at.astimezone(ET).date())
    # Only current prices reach the email, dashboard, Sheet and history: GasBuddy keeps showing a
    # station's last report for days, and Ajith asked that old ones never be shown.
    fresh = [s for s in stations if not s.get("stale")]
    if len(fresh) < len(stations):
        print(f"Hiding {len(stations) - len(fresh)} of {len(stations)} stations whose price is over 12 h old.")
    if not fresh:
        print("Every price is over 12 h old (overnight lull); nothing logged or sent.")
        return 0
    stations = fresh

    mode = get_commute_mode()
    print(f"Detected commute mode: {mode}")

    today = fetched_at.astimezone(ET).date()          # the prices' day, not the run's
    home = [s for s in stations if s["zip"] == gas_cadence.HOME_ZIP]
    home_price = min(s["price"] for s in home) if home else None
    history = us_fuel_forecast.load_station_history()      # read before today's prices are added
    state = gas_cadence.load_state()
    decision = gas_cadence.decide(mode, home_price, history, state, today,
                                  force=os.environ.get("FORCE_EMAIL", "false").lower() == "true")
    print(f"Email decision: {'SEND' if decision.send else 'skip'} ({decision.note})")

    us_fuel_forecast.record_stations(stations, today)
    log_to_sheets(stations)
    fuel_db.log_daily_cheapest(today, stations[0]["name"], stations[0]["zip"], stations[0]["price"])  # Supabase dual-write

    try:
        outlook = us_fuel_forecast.forecast(
            best_price=stations[0]["price"], tank_gal=TANK_CAPACITY_GAL,
            station_history=us_fuel_forecast.load_station_history(), best_station=stations[0]["name"],
        )
    except Exception as e:  # the outlook is an extra; never let it cost the digest
        print(f"ML outlook skipped: {e}")
        outlook = None

    # Grade yesterday's Norwalk prediction, relearn, predict tomorrow (once a day).
    graded, made, learned = price_predictor.run_daily(
        today, home_price, outlook.expected_cents if outlook else None)
    if graded:
        print(f"Prediction graded: {graded['note']}")
        log_prediction(graded)
        fuel_db.log_prediction(graded)
    prediction_lines = price_predictor.summary_lines(graded, made, learned)

    subject, text_summary, html_content = build_email_content(stations, mode, outlook, prediction_lines,
                                                              decision=decision, learned=learned)
    try:  # the phone dashboard is an extra too; it shows this same email, address scrubbed
        gas_dashboard.write(stations, fetched_at, us_fuel_forecast.load_station_history(), zip_order=ZIP_CODES,
                            outlook_lines=us_fuel_forecast.outlook_lines(outlook) if outlook else [],
                            prediction_lines=prediction_lines, decision_note=decision.note)
        gas_dashboard.write_email_copy(html_content, private=[RECEIVER_EMAIL, SENDER_EMAIL])
    except Exception as e:
        print(f"Dashboard skipped: {e}")

    sent = False
    if decision.send:
        if decision.reason == "low":
            subject = f"📉 Norwalk low: ${home_price:.3f}/gal — " + subject.lstrip("⛽ ")

        print("Sending fuel price digest email...")
        sent = send_email_smtp(subject, text_summary, html_content)
        if sent:
            gas_cadence.save_state(gas_cadence.mark_sent(state, decision, mode, home_price, today))
        else:
            print("Email dispatch FAILED.")

    log_price_run(stations, mode, decision.reason if sent else "")
    return 0 if sent or not decision.send else 1


async def fetch_only() -> int:
    """Mac side: fetch and write data/gas_snapshot.json. No secrets, no Sheet, no email."""
    stations = await fetch_gas_prices()
    if not stations:
        print("No stations found; snapshot left unchanged.")
        return 1
    snap = gas_snapshot.save(stations)
    print(f"Wrote {len(stations)} stations to {gas_snapshot.SNAPSHOT_PATH.name} ({snap['fetched_at']}).")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(fetch_only() if "--fetch-only" in sys.argv else main()) or 0)
