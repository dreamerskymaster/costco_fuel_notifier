"""Per-gallon loyalty perks that come off the pump price BEFORE the card reward is applied.

Net price = (listed price - perk cents) x (1 - card reward rate), because the card pays back a percentage of
what is actually charged. Perks are brand-level and date-aware; stdlib only.

Each perk: brands (matched against the station name), cents off per gallon, optional date window
(start/end inclusive), optional only_dates, optional weekdays (Mon=0 ... Sun=6), a short label, max gallons,
and `verified`: "ajith" = Ajith told us / forwarded the email; "web" = public programme terms we read but
could not match to his account; both are shown to him honestly in `perk_note`.

Edit PERKS to change what the gas tracker subtracts. Nothing here talks to the network.
"""
from __future__ import annotations

import re
from datetime import date, timedelta

PERKS = [
    {   # Ajith 2026-12-16: "Shell 5c off". Shell Fuel Rewards pays 3/5/10 cents by tier; he reports 5.
        "id": "shell_fuel_rewards", "brands": ["shell"], "cents": 5, "label": "Shell Fuel Rewards 5¢",
        "max_gal": 20, "verified": "ajith",
    },
    {   # Shell Fuel Rewards email 2026-12-16 23:41 UTC: "extra 15c/gal ... Activate this reward and fill on 12/20".
        "id": "shell_dec20_offer", "brands": ["shell"], "cents": 15, "label": "Shell email offer +15¢ (activate first)",
        "only_dates": ["2026-12-20"], "max_gal": 20, "verified": "ajith", "needs_activation": True,
    },
    {   # Amazon Prime + bp earnify: 10c/gal on bp and Amoco all year (5c earnify + 5c Prime), per Amazon/bp terms.
        "id": "bp_prime", "brands": ["bp", "amoco"], "cents": 10, "label": "bp earnify + Prime 10¢",
        "max_gal": 35, "verified": "web",
    },
    {   # Amazon "Fuel Up Fridays": 20c/gal total on one Friday fill, Oct 2 2026 - Jan 29 2027, up to 35 gal.
        "id": "bp_prime_friday", "brands": ["bp", "amoco"], "cents": 10, "label": "Prime Fuel Up Friday +10¢ (20¢ total)",
        "weekdays": [4], "start": "2026-10-02", "end": "2027-01-29", "max_gal": 35, "verified": "web",
    },
]

_BRAND_RES = {}


def _brand_re(brand: str):
    if brand not in _BRAND_RES:
        _BRAND_RES[brand] = re.compile(r"(?<![a-z0-9])" + re.escape(brand) + r"(?![a-z0-9])")
    return _BRAND_RES[brand]


def _active(perk: dict, day: date) -> bool:
    if perk.get("only_dates"):
        return day.isoformat() in perk["only_dates"]
    if perk.get("start") and day.isoformat() < perk["start"]:
        return False
    if perk.get("end") and day.isoformat() > perk["end"]:
        return False
    if perk.get("weekdays") is not None and day.weekday() not in perk["weekdays"]:
        return False
    return True


def _matches(perk: dict, station_name: str) -> bool:
    name = (station_name or "").lower()
    return any(_brand_re(b).search(name) for b in perk["brands"])


def perks_for(station_name: str, day: date) -> list[dict]:
    """Perks that apply to this station on this day."""
    return [p for p in PERKS if _matches(p, station_name) and _active(p, day)]


def cents_off(station_name: str, day: date) -> int:
    return sum(p["cents"] for p in perks_for(station_name, day))


def note_for(station_name: str, day: date) -> str:
    """One short line like 'Shell Fuel Rewards 5¢ + Shell email offer +15¢ (activate first) = 20¢ off/gal'."""
    ps = perks_for(station_name, day)
    if not ps:
        return ""
    total = sum(p["cents"] for p in ps)
    parts = " + ".join(p["label"] for p in ps)
    flag = " (confirm in app)" if any(p["verified"] == "web" for p in ps) else ""
    return f"{parts} = {total}¢ off/gal{flag}"


def apply_to_station(s: dict, day: date, discount_rate: float | None = None) -> dict:
    """Recompute net price and perk fields on one station dict (in place) from its LISTED price."""
    price = s.get("price")
    if not price:
        return s
    rate = discount_rate if discount_rate is not None else s.get("discount_rate")
    if rate is None:
        rate = {"Citi Costco (4%)": 0.04, "Base Rate (1%)": 0.01, "Citi 4% / Amex 3%": 0.04}.get(s.get("best_card"), 0.0)
    cents = cents_off(s.get("name", ""), day)
    net = round(max(price - cents / 100.0, 0.0) * (1 - rate), 2)
    s["perk_cents"] = cents
    s["perk_note"] = note_for(s.get("name", ""), day)
    s["net_price"] = net
    s["formatted_net_price"] = f"${net:.2f}"
    return s


def refresh_stations(stations: list[dict], day: date) -> list[dict]:
    """Re-apply perks to every station (so the repo is the single source, whatever box fetched the prices),
    then sort cheapest-net first like fetch_gas_prices does."""
    for s in stations:
        apply_to_station(s, day)
    stations.sort(key=lambda s: s["net_price"])
    return stations


def upcoming_notes(today: date, days: int = 7, names: list[str] | None = None) -> list[str]:
    """Heads-ups for perks starting in the next `days` days that are NOT active today (e.g. Shell +15¢ on the 20th)."""
    out = []
    for p in PERKS:
        if p.get("weekdays") is not None and not p.get("only_dates"):
            continue                                   # recurring perks are already in each station's note
        for i in range(1, days + 1):
            d = today + timedelta(days=i)
            if _active(p, d) and not _active(p, today) and p.get("only_dates"):
                out.append(f"{d.strftime('%a %b')} {d.day}: {p['label']}.")
                break
    return out
