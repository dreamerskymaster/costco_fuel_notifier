"""Render the US gas digest and the USD->INR brief to files. Sends nothing.

    .venv/bin/python scripts/preview_emails.py                      # -> docs/previews/after_*
    .venv/bin/python scripts/preview_emails.py --prefix before --code <old checkout>

Gas: rendered from data/gas_snapshot.json exactly as gas_tracker.main() would,
but nothing is written: no Sheet, no data/*.csv or state, no dashboard, no SMTP.
The prediction log is graded in memory only.

USD->INR: runs `usd_inr_tracker.py --mode dry-run` (the repo's own preview path)
in a temp folder. Live inputs (spot, 5-year history, provider quotes, context)
are fetched once and saved to --fixture (git-ignored data/cache by default), so a
second run, e.g. of older code, renders from exactly the same numbers. The rate
gate is bypassed (a preview must always render) and send_email/save_state are
replaced with stubs that raise or do nothing.

`--code DIR` imports the pipeline modules from another checkout (with its own
data/ folder) so a before/after pair uses identical inputs.
"""

from __future__ import annotations

import argparse
import contextlib
import inspect
import io
import json
import os
import re
import shutil
import sys
import tempfile
from datetime import date, datetime
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent


def visible_words(html: str) -> int:
    text = re.sub(r"<(style|head)[^>]*>.*?</\1>", " ", html, flags=re.S | re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    return len(re.sub(r"&[a-z#0-9]+;", " ", text).split())


def gas(out: Path, prefix: str, mode: str) -> dict:
    import gas_cadence
    import gas_dashboard
    import gas_snapshot
    import gas_tracker
    import price_predictor as pp
    import us_fuel_forecast as u

    snap = gas_snapshot.load(Path(gas_tracker.__file__).parent / "data" / "gas_snapshot.json")
    stations = [s for s in snap["stations"] if not s.get("stale")]
    fetched_at = datetime.fromisoformat(snap["fetched_at"])
    today = fetched_at.astimezone(gas_tracker.ET).date()
    home = [s for s in stations if s["zip"] == gas_cadence.HOME_ZIP]
    home_price = min(s["price"] for s in home) if home else None
    history = u.load_station_history()
    decision = gas_cadence.decide(mode, home_price, history, gas_cadence.load_state(), today)
    outlook = u.forecast(best_price=stations[0]["price"], tank_gal=gas_tracker.TANK_CAPACITY_GAL,
                         station_history=history, best_station=stations[0]["name"])
    rows = pp.load()                                       # graded in memory, never saved
    graded = pp.grade(rows, today, home_price) if home_price is not None else None
    made = next((r for r in rows if r["made_on"] == today.isoformat()), None)
    if made is None and home_price is not None:
        made = pp.predict(rows, today, home_price, outlook.expected_cents)
    learned = pp.learn(rows)
    lines = pp.summary_lines(graded, made, learned)

    build = gas_tracker.build_email_content
    kwargs = {}
    if "decision" in inspect.signature(build).parameters:
        kwargs = {"decision": decision, "learned": learned}
    subject, text, html = build(stations, mode, outlook, lines, **kwargs)
    html = gas_dashboard.scrub(html)
    text = gas_dashboard.scrub(text)
    suffix = "" if mode == "REGULAR" else f"_{mode.split('_')[0].lower()}"
    (out / f"{prefix}_gas{suffix}.html").write_text(html)
    (out / f"{prefix}_gas{suffix}.txt").write_text(f"Subject: {subject}\n\n{text}")
    return {"subject": subject, "text_lines": len([x for x in text.splitlines() if x.strip()]),
            "text_words": len(text.split()), "html_words": visible_words(html)}


def _load_fixture(path: Path):
    import fx_data
    raw = json.loads(path.read_text())
    s = raw["spot"]
    spot = fx_data.SpotQuote(s["rate"], s["source"], datetime.fromisoformat(s["as_of"]), s["previous_close"])
    series = fx_data.Series(raw["history"]["symbol"], raw["history"]["dates"], raw["history"]["closes"])
    quotes = [fx_data.ProviderQuote(**q) for q in raw["quotes"]]
    return date.fromisoformat(raw["today"]), spot, series, quotes, raw["context"]


def _record_fixture(path: Path, today: date) -> None:
    import fx_data
    spot = fx_data.fetch_spot()
    series = fx_data.fetch_pair_history(years=5)
    quotes = fx_data.fetch_provider_quotes(3000.0)
    try:
        context = fx_data.fetch_context_markers()
    except fx_data.DataUnavailable:
        context = {}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "today": today.isoformat(),
        "spot": {"rate": spot.rate, "source": spot.source, "as_of": spot.as_of.isoformat(),
                 "previous_close": spot.previous_close},
        "history": {"symbol": series.symbol, "dates": series.dates, "closes": series.closes},
        "quotes": [q.__dict__ for q in quotes],
        "context": context,
    }, indent=1))


def fx(out: Path, prefix: str, fixture: Path) -> dict:
    import email_thread
    import fx_data
    import usd_inr_tracker as t

    if not fixture.exists():
        _record_fixture(fixture, t.local_today())
    today, spot, series, quotes, context = _load_fixture(fixture)

    def no_send(*_a, **_k):
        raise RuntimeError("preview must not send")

    work = Path(tempfile.mkdtemp())
    buf = io.StringIO()
    cwd = os.getcwd()
    try:
        os.chdir(work)
        with mock.patch.object(fx_data, "fetch_spot", return_value=spot), \
                mock.patch.object(fx_data, "fetch_pair_history", return_value=series), \
                mock.patch.object(fx_data, "fetch_provider_quotes", return_value=quotes), \
                mock.patch.object(fx_data, "fetch_context_markers", return_value=context), \
                mock.patch.object(t, "local_today", return_value=today), \
                mock.patch.object(email_thread, "has_rate_changed", return_value=True), \
                mock.patch.object(t, "save_state"), mock.patch.object(t, "append_history", side_effect=no_send), \
                mock.patch.object(t, "send_email", side_effect=no_send), \
                mock.patch.dict(os.environ, {"CURRENT_PROVIDER": os.environ.get("CURRENT_PROVIDER", "Remitly")}), \
                contextlib.redirect_stdout(buf):
            t.main(["--mode", "dry-run"])
    finally:
        os.chdir(cwd)
    html = (work / "preview.html").read_text()
    (out / f"{prefix}_fx.html").write_text(html)
    text_file = work / "preview.txt"
    info = {"html_words": visible_words(html)}
    if text_file.exists():
        text = text_file.read_text()
        (out / f"{prefix}_fx.txt").write_text(text)
        info.update(text_lines=len([x for x in text.splitlines() if x.strip()]), text_words=len(text.split()))
    shutil.rmtree(work, ignore_errors=True)
    return info


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--prefix", default="after")
    ap.add_argument("--code", type=Path, default=ROOT, help="checkout whose modules are rendered")
    ap.add_argument("--out", type=Path, default=ROOT / "docs" / "previews")
    ap.add_argument("--fixture", type=Path, default=ROOT / "data" / "cache" / "preview_fx_inputs.json")
    ap.add_argument("--modes", default="REGULAR", help="comma list: REGULAR,FRIDAY_DEPARTURE,SUNDAY_RETURN")
    args = ap.parse_args()
    code = args.code.resolve()
    sys.path.insert(0, str(code))
    for k in ("SENDER_EMAIL", "SENDER_PASSWORD", "RECEIVER_EMAIL"):   # a preview never needs mail secrets
        os.environ.pop(k, None)
    args.out.mkdir(parents=True, exist_ok=True)
    for mode in args.modes.split(","):
        print(f"gas {mode}:", gas(args.out, args.prefix, mode))
    print("fx:", fx(args.out, args.prefix, args.fixture.resolve()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
