"""Which area the US gas digest watches: GAS_REGION=ct_ny (default) or nj.

Ajith, 2026-12-04: no New Jersey trips for the next two months, so the digest looks at Costco gas near
Norwalk / Milford CT and nearby NY. To go back to the Norwalk <-> Jersey City corridor in February, change
DEFAULT_REGION below to "nj" (one line, merged to main). The GAS_REGION environment variable overrides it for
local runs. The NJ code and ZIPs are unchanged, only unselected.

The PC fetch (gas_fetch.ps1) runs `gas_tracker.py --fetch-only` from a checkout of main with no GAS_REGION, so
it follows DEFAULT_REGION after its next `git pull`; nothing on the PC needs editing. Keep GAS_REGION unset
there, or the fetch and the cloud run would disagree about the area.

Costco gas sites: OpenStreetMap amenity=fuel, brand Costco (checked 2026-12-04: Milford 41.2498,-73.0240 on Boston
Post Rd; Brookfield; Waterbury; New Rochelle; Nanuet); the ZIP is the one whose centre (zippopotam.us) is nearest. GasBuddy decides what a ZIP search
returns, so a Costco only shows up once a price has been fetched for it.
"""

from __future__ import annotations

import os

DEFAULT_REGION = "ct_ny"

_NJ_ZIPS = {
    "06854": ("Norwalk", "CT", "Norwalk (Home)"),
    "06901": ("Stamford", "CT", "Stamford (I-95)"),
    "10801": ("New Rochelle", "NY", "New Rochelle (Costco)"),
    "07657": ("Ridgefield", "NJ", "Ridgefield (Rt 46 / GWB Exit)"),
    "07608": ("Teterboro", "NJ", "Teterboro (Costco)"),
    "07601": ("Hackensack", "NJ", "Hackensack (Rt 17 Corridor)"),
    "07047": ("North Bergen", "NJ", "North Bergen (Tonnelle Ave)"),
    "07032": ("Kearny", "NJ", "Kearny (Rt 7 / ~2 mi West)"),
    "07306": ("Jersey City", "NJ", "Jersey City (Westside Ave)"),
    "07305": ("Jersey City", "NJ", "Jersey City (Route 440 / Speedway)"),
    "07002": ("Bayonne", "NJ", "Bayonne (Costco / ~4 mi South)"),
}

_CT_NY_ZIPS = {
    "06854": ("Norwalk", "CT", "Norwalk (Home)"),
    "06460": ("Milford", "CT", "Milford (Costco)"),
    "06901": ("Stamford", "CT", "Stamford (I-95)"),
    "06610": ("Bridgeport", "CT", "Bridgeport"),
    "06804": ("Brookfield", "CT", "Brookfield (Costco)"),
    "06705": ("Waterbury", "CT", "Waterbury (Costco)"),
    "10573": ("Port Chester", "NY", "Port Chester (I-95)"),
    "10701": ("Yonkers", "NY", "Yonkers"),
    "10801": ("New Rochelle", "NY", "New Rochelle (Costco)"),
    "10954": ("Nanuet", "NY", "Nanuet (Costco)"),
}


def _spec(zips: dict, costcos: tuple, **kw) -> dict:
    return {"zip_codes": list(zips),
            "zip_meta": {z: {"city": c, "state": s, "label": l} for z, (c, s, l) in zips.items()},
            "costcos": costcos, **kw}


REGIONS = {
    "nj": _spec(_NJ_ZIPS, (("07608", "Teterboro, NJ"), ("07002", "Bayonne, NJ"), ("10801", "New Rochelle, NY")),
                name="Norwalk ↔ Jersey City", trend_label="NJ Costco", trend_costco_zips=("07002", "07608"),
                weekend_modes=("FRIDAY_DEPARTURE", "SUNDAY_RETURN")),
    "ct_ny": _spec(_CT_NY_ZIPS, (("06460", "Milford, CT"), ("06804", "Brookfield, CT"), ("06705", "Waterbury, CT"),
                                 ("10801", "New Rochelle, NY"), ("10954", "Nanuet, NY")),
                   name="Norwalk · Milford · NY", trend_label="CT/NY Costco",
                   trend_costco_zips=("06460", "06804", "06705", "10801", "10954"),
                   weekend_modes=("FRIDAY_FILLUP",)),
}


def name() -> str:
    value = (os.environ.get("GAS_REGION") or DEFAULT_REGION).strip().lower().replace("-", "_")
    return value if value in REGIONS else DEFAULT_REGION


def get() -> dict:
    return REGIONS[name()]
