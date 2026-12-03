#!/usr/bin/env python3
"""USD to INR remittance notifier: what to send with, and whether today is the day.

Run modes
    digest  - the full daily email (default)
    alert   - stay silent unless something is genuinely worth interrupting for
    dry-run - render to preview.html and print a summary, send nothing

The ordering of this report reflects what the backtest actually found. Provider
selection is a certain saving of roughly a thousand rupees a month on a $3,000
transfer; the timing rule, measured walk-forward over 45 monthly windows, is
worth about sixteen rupees and is statistically indistinguishable from zero. So
the provider call leads, and the timing call is reported with its own track
record attached so it can never quietly overclaim.
"""

from __future__ import annotations

import argparse
import csv
import html as html_lib
import json
import smtplib
import ssl
import sys
from dataclasses import asdict
from datetime import date, datetime, timedelta
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path
from statistics import median
from zoneinfo import ZoneInfo

import numpy as np

import email_thread  # shared threading + rate-change gating
import fx_data
import fx_outlook
import fx_providers as provider_module
from fx_backtest import BacktestResult, run_backtest
from fx_config import DATA_DIR, HISTORY_CSV, STATE_JSON, Config, load_events
from fx_signals import TRADING_DAYS, Decision, Stats, compute_stats, decide, fit_trend_model

HISTORY_FIELDS = [
    "date",
    "spot",
    "verdict",
    "score",
    "reservation_rate",
    "edge_pct",
    "best_provider",
    "best_received_inr",
    "current_provider_received_inr",
    "days_left",
]

GOOD = "#15803d"
BAD = "#b91c1c"
WARN = "#b45309"
ACCENT = "#6b21a8"
INK = "#1f2937"
MUTED = "#6b7280"
ET = ZoneInfo("America/New_York")


def local_today() -> date:
    """Today's date in America/New_York, so late CI runners match US dates."""
    return datetime.now(ET).date()


# --------------------------------------------------------------------------
# formatting
# --------------------------------------------------------------------------

def inr(amount: float, decimals: int = 0) -> str:
    """Format with Indian digit grouping: 286567 -> 2,86,567."""
    negative = amount < 0
    rounded = f"{abs(amount):.{decimals}f}"
    digits, _, fraction_digits = rounded.partition(".")
    fraction = f".{fraction_digits}" if fraction_digits else ""
    if len(digits) > 3:
        head, tail = digits[:-3], digits[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        digits = ",".join(parts + [tail])
    return f"{'-' if negative else ''}{digits}{fraction}"


def signed_pct(value: float | None, decimals: int = 2) -> str:
    return "n/a" if value is None else f"{value:+.{decimals}f}%"


# --------------------------------------------------------------------------
# send window
# --------------------------------------------------------------------------

def compute_window(today: date, payday_day: int, flex_days: int) -> tuple[date, date, int, int]:
    """Resolve the active send window.

    Returns (payday, deadline, business days left, business days in window).
    Once a window has closed, the next month's window becomes the active one,
    so the tool never sits in a permanently expired state.
    """
    payday = today.replace(day=payday_day)
    deadline = payday + timedelta(days=flex_days)
    if today > deadline:
        month = payday.month + 1
        year = payday.year + (month > 12)
        payday = date(year, 1 if month > 12 else month, payday_day)
        deadline = payday + timedelta(days=flex_days)

    reference = max(today, payday)
    days_left = int(np.busday_count(reference, deadline)) if deadline > reference else 0
    total_window = max(int(np.busday_count(payday, deadline)), 1)
    return payday, deadline, max(days_left, 0), total_window


# --------------------------------------------------------------------------
# persistence: CSV history plus a small JSON state file, both committed by CI
# --------------------------------------------------------------------------

def load_state() -> dict:
    if not STATE_JSON.exists():
        return {}
    try:
        return json.loads(STATE_JSON.read_text())
    except (json.JSONDecodeError, OSError):
        return {}


def save_state(state: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    STATE_JSON.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n")


def append_history(row: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    is_new = not HISTORY_CSV.exists()
    with HISTORY_CSV.open("a", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=HISTORY_FIELDS)
        if is_new:
            writer.writeheader()
        writer.writerow({key: row.get(key, "") for key in HISTORY_FIELDS})


def record_markups(state: dict, report: provider_module.ProviderReport, today: str) -> dict[str, float]:
    """Keep a rolling markup history per provider and return trailing medians.

    This is what makes an expired promotional rate visible: a provider whose
    spread has widened well past its own norm gets flagged rather than silently
    costing a transfer.
    """
    tracked = state.setdefault("markup_history", {})
    baselines: dict[str, float] = {}
    for view in report.views:
        key = view.quote.name.strip().lower()
        entries = tracked.setdefault(key, [])
        if not any(entry.get("date") == today for entry in entries):
            entries.append({"date": today, "markup": round(view.quote.markup_pct, 4)})
        del entries[:-60]  # keep roughly two months of observations
        prior = [entry["markup"] for entry in entries if entry.get("date") != today]
        if len(prior) >= 5:
            baselines[key] = float(median(prior))
    return baselines


# --------------------------------------------------------------------------
# alerting
# --------------------------------------------------------------------------

def alert_reasons(
    stats: Stats,
    decision: Decision,
    report: provider_module.ProviderReport,
    config: Config,
    state: dict,
    today: date,
) -> list[str]:
    """Conditions worth interrupting for. Empty list means stay quiet."""
    reasons: list[str] = []

    percentile_1y = stats.percentile.get(252)
    if percentile_1y is not None and percentile_1y >= config.alert_percentile:
        reasons.append(
            f"Rate is better than {percentile_1y:.0f}% of the last 12 months "
            f"(alert threshold {config.alert_percentile:.0f}%)."
        )
    if stats.spot >= stats.high_52w:
        reasons.append(f"New 52-week high for USD/INR at {stats.spot:.3f}.")
    if decision.days_left <= 1:
        reasons.append(f"Send deadline {decision.deadline} is here; this window closes.")
    for warning in report.warnings:
        if "promotional" in warning:
            reasons.append(warning)

    if not reasons:
        return []

    # At most one alert per calendar day, always (even on deadline days).
    # Multi-day cooldown only skips non-deadline alerts.
    last_raw = state.get("last_alert_date")
    if last_raw:
        try:
            last = datetime.strptime(last_raw, "%Y-%m-%d").date()
            if last == today:
                return []
            if (today - last).days < config.alert_cooldown_days and decision.days_left > 1:
                return []
        except ValueError:
            pass

    # If today's digest already went out, don't repeat it unless spot moved >= 0.15%.
    if state.get("last_digest_date") == today.isoformat():
        digest_spot = state.get("last_digest_spot")
        if digest_spot is not None and not isinstance(digest_spot, bool):
            try:
                prior_spot = float(digest_spot)
            except (TypeError, ValueError):
                prior_spot = 0.0
            if prior_spot > 0 and abs(stats.spot - prior_spot) / prior_spot * 100.0 < 0.15:
                return []
    return reasons


# --------------------------------------------------------------------------
# email rendering
# --------------------------------------------------------------------------

def _card(title: str, body: str, colour: str = ACCENT) -> str:
    return f"""
    <tr><td style="padding:0 0 18px 0;">
      <table width="100%" cellpadding="0" cellspacing="0" style="border:1px solid #e5e7eb;border-radius:10px;overflow:hidden;">
        <tr><td style="background:{colour};color:#ffffff;padding:10px 14px;font:600 13px/1.4 -apple-system,Segoe UI,Roboto,sans-serif;letter-spacing:.3px;">{title}</td></tr>
        <tr><td style="padding:14px;background:#ffffff;font:400 14px/1.55 -apple-system,Segoe UI,Roboto,sans-serif;color:{INK};">{body}</td></tr>
      </table>
    </td></tr>"""


def send_target(closes: list[float], percentile: float, window: int = TRADING_DAYS) -> float | None:
    """The rate the timing rule waits for: today's rate must be above this to beat
    `percentile`% of the last `window` closes (same count as compute_stats)."""
    prior = np.sort(np.asarray(closes[-window:-1], dtype=float))
    needed = int(np.ceil(percentile / 100.0 * min(window, len(closes))))
    if needed <= 0 or needed > len(prior):
        return None
    return float(prior[needed - 1])


def _short_date(raw: str) -> str:
    return datetime.strptime(raw, "%Y-%m-%d").strftime("%b %d")


def _rupees(value: float) -> str:
    return f"{'+' if value >= 0 else '-'}₹{inr(abs(value))}"


def brief_lines(
    spot: fx_data.SpotQuote,
    stats: Stats,
    decision: Decision,
    report: provider_module.ProviderReport,
    backtest: BacktestResult,
    events: list[dict],
    config: Config,
    alerts: list[str],
    fx_view: "fx_outlook.FxOutlook | None" = None,
    target: float | None = None,
    payday: date | None = None,
    today: date | None = None,
) -> dict:
    """Everything the brief says, as short lines. build_text and build_html render the same dict.

    The reasoning behind each line (why provider choice leads, how the timing rule
    and the range were tested) is in ARCHITECTURE.md, not in the email.
    """
    today = today or local_today()
    out: dict = {"head": f"USD/INR {stats.spot:.2f} mid-market · ${config.send_amount:,.0f} ≈ "
                         f"₹{inr(config.send_amount * stats.spot)}"}
    out["why"] = f"Why now: {' '.join(alerts)}" if alerts else ""

    best, mine = report.best, report.find(config.current_provider)
    if best:
        yours = " (yours)" if mine is best else ""
        out["send"] = (f"Send with: {best.display_name}{yours} → ₹{inr(best.quote.received_inr)} on "
                       f"${config.send_amount:,.0f} (best of {len(report.views)}; worst ₹{inr(report.worst.quote.received_inr)})")
        gap = best.quote.received_inr - mine.quote.received_inr if mine and mine is not best else 0.0
        out["switch"] = (f"Switching from {mine.display_name} adds ₹{inr(gap)} (₹{inr(gap * 12)} a year)."
                         if gap > 0 else "")
    else:
        out["send"] = "Send with: provider feed unavailable this run; compare in your app."
        out["switch"] = ""

    window = f"deadline {_short_date(decision.deadline)}, {decision.days_left} business days left"
    if payday and today < payday:
        window = f"window opens {payday:%b %d}, " + window
    if decision.verdict == "HOLD":
        bar = f" for above {target:.2f}" if target else ""
        out["timing"] = f"Timing: HOLD{bar} ({config.alert_percentile:.0f}th percentile of 12 months); {window}."
    elif decision.verdict == "FORCED_SEND":
        out["timing"] = f"Timing: SEND TODAY, the window closes ({_short_date(decision.deadline)})."
    else:
        level = stats.percentile.get(TRADING_DAYS)
        why = f"beats {level:.0f}% of 12 months" if level is not None and level >= config.alert_percentile \
            else "waiting is not worth the risk"
        out["timing"] = f"Timing: SEND now ({why}); {window}."

    upcoming = sorted((e for e in events if today.isoformat() <= e.get("date", "") <= decision.deadline),
                      key=lambda e: e["date"])
    out["events"] = ("Next events: " + " · ".join(f"{_short_date(e['date'])} {e['label']}" for e in upcoming)
                     if upcoming else "Next events: none before the deadline.")

    two_weeks = fx_view.views[0] if fx_view and fx_view.views else None
    out["outlook"] = (fx_outlook.summary_line(two_weeks, fx_view.spot, config.send_amount)
                      if two_weeks else "Outlook: unavailable this run.")

    out["providers"] = [
        (view.display_name + (" (yours)" if mine is view else "") + (" ⚠️ worse than usual" if view.promo_expired else ""),
         view.quote.received_inr, view.inr_vs_best)
        for view in report.views[:5]
    ]
    out["caption"] = (f"Top {len(out['providers'])} of {len(report.views)} (Wise comparison feed; confirm in app):"
                      if report.views else "")

    record = f"Model: timing rule {_rupees(backtest.inr_gain_per_month)}/month vs payday over {backtest.n} months"
    if two_weeks and two_weeks.coverage is not None:
        record += f"; 2-week range held {two_weeks.coverage:.0%}"
    out["footer"] = record + "."
    return out


def subject_line(stats: Stats, decision: Decision, report: provider_module.ProviderReport, alerts: list[str]) -> str:
    verdict_tag = {"SEND_NOW": "SEND", "HOLD": "HOLD", "FORCED_SEND": "SEND TODAY"}[decision.verdict]
    prefix = "⚡ " if alerts else ""
    best_name = report.best.display_name if report.best else "rate only"
    return f"{prefix}USD→INR ₹{stats.spot:.2f} · {verdict_tag} · {best_name}"


def build_text(parts: dict) -> str:
    # The subject already carries the rate, so the text part starts with the decision.
    lines = [parts["why"], parts["send"], parts["switch"], parts["timing"],
             parts["events"], parts["outlook"], parts["caption"]]
    lines += [f"{i}. {name}: ₹{inr(got)}" + ("" if i == 1 else f" ({_rupees(-abs(vs))})")
              for i, (name, got, vs) in enumerate(parts["providers"], 1)]
    lines.append(parts["footer"])
    return "\n".join(line for line in lines if line) + "\n"


def build_html(parts: dict, decision: Decision) -> str:
    esc = html_lib.escape
    colour = {"SEND_NOW": GOOD, "HOLD": WARN, "FORCED_SEND": BAD}[decision.verdict]
    p = "margin:0 0 8px 0;"
    body = []
    if parts["why"]:
        body.append(f"<p style='{p}color:{BAD};font-weight:600;'>{esc(parts['why'])}</p>")
    body.append(f"<p style='{p}font-weight:700;font-size:16px;'>{esc(parts['send'])}</p>")
    if parts["switch"]:
        body.append(f"<p style='{p}color:{GOOD};font-weight:600;'>{esc(parts['switch'])}</p>")
    body.append(f"<p style='{p}color:{colour};font-weight:700;'>{esc(parts['timing'])}</p>")
    body.append(f"<p style='{p}'>{esc(parts['events'])}</p>")
    body.append(f"<p style='{p}'>{esc(parts['outlook'])}</p>")
    best_row = ' style="background:#f0fdf4;"'
    rows = "".join(
        f"<tr{best_row if i == 0 else ''}>"
        f"<td style='padding:4px 6px;border-bottom:1px solid #f3f4f6;'>{esc(name)}</td>"
        f"<td style='padding:4px 6px;border-bottom:1px solid #f3f4f6;font-weight:600;' align='right'>₹{inr(got)}</td>"
        f"<td style='padding:4px 6px;border-bottom:1px solid #f3f4f6;color:{BAD};' align='right'>"
        f"{'best' if i == 0 else esc(_rupees(-abs(vs)))}</td></tr>"
        for i, (name, got, vs) in enumerate(parts["providers"]))
    table = (f"<div style='font-size:12px;color:{MUTED};margin:4px 0;'>{esc(parts['caption'])}</div>"
             f"<table width='100%' cellpadding='0' cellspacing='0' style='font:400 13px/1.4 -apple-system,Segoe UI,Roboto,sans-serif;'>{rows}</table>"
             if rows else "")
    return f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>USD → INR remittance brief</title></head>
<body style="margin:0;padding:0;background:#f3f4f6;">
<table width="100%" cellpadding="0" cellspacing="0" style="background:#f3f4f6;padding:16px 0;">
<tr><td align="center">
<table width="600" cellpadding="0" cellspacing="0" style="max-width:600px;width:100%;background:#ffffff;border:1px solid #e5e7eb;border-radius:10px;">
  <tr><td style="background:{ACCENT};color:#ffffff;padding:12px 16px;border-radius:10px 10px 0 0;font:600 14px/1.4 -apple-system,Segoe UI,Roboto,sans-serif;">{esc(parts['head'])}</td></tr>
  <tr><td style="padding:14px 16px;font:400 14px/1.5 -apple-system,Segoe UI,Roboto,sans-serif;color:{INK};">
    {''.join(body)}
    {table}
  </td></tr>
  <tr><td style="padding:10px 16px;border-top:1px solid #e5e7eb;font:400 11px/1.4 -apple-system,sans-serif;color:{MUTED};">{esc(parts['footer'])}</td></tr>
</table>
</td></tr></table>
</body></html>"""


# --------------------------------------------------------------------------
# delivery
# --------------------------------------------------------------------------

def send_email(config: Config, subject: str, html: str, text: str | None = None) -> None:
    """Send the digest via SMTP, threading same-day messages into one conversation.

    The first email of each calendar day becomes the thread anchor (its
    Message-ID is stored in ``data/thread_state.json``).  Subsequent calls on
    the same day attach ``In-Reply-To`` and ``References`` headers so that
    Gmail and other IMAP clients group them into a single thread.
    """
    thread_headers = email_thread.get_thread_headers("usd_inr")
    mid = email_thread.mark_sent("usd_inr")

    message = MIMEMultipart("alternative")
    message["Subject"] = subject
    message["From"] = config.sender_email
    # Every recipient is BCC: the visible To is the sender's own address, and
    # the real recipients go only in the SMTP envelope below. No Bcc header is
    # written, because smtplib would transmit it verbatim and expose the list.
    message["To"] = config.sender_email
    message["Message-ID"] = mid
    for header_name, header_value in thread_headers.items():
        message[header_name] = header_value
    if text:
        message.attach(MIMEText(text, "plain"))
    message.attach(MIMEText(html, "html"))

    context = ssl.create_default_context()
    with smtplib.SMTP(config.smtp_server, config.smtp_port, timeout=30) as server:
        server.starttls(context=context)
        server.login(config.sender_email, config.sender_password)
        server.sendmail(config.sender_email, config.receivers, message.as_string())
    thread_note = "(new thread)" if not thread_headers else "(threaded reply)"
    print(f"Email sent to {len(config.receivers)} recipient(s), all BCC {thread_note}")


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("digest", "alert", "dry-run"), default="digest")
    parser.add_argument("--history-years", type=int, default=5, help="years of history to fit and backtest on")
    args = parser.parse_args(argv)

    config = Config()
    today = local_today()

    problems = config.validate()
    if problems and args.mode != "dry-run":
        print("Configuration errors:", file=sys.stderr)
        for problem in problems:
            print(f"  - {problem}", file=sys.stderr)
        return 2

    # --- data ---
    spot = fx_data.fetch_spot()
    series = fx_data.fetch_pair_history(years=args.history_years)
    closes = list(series.closes)
    dates = list(series.dates)
    # The live intraday print is more current than the last daily bar; use it as
    # today's observation rather than appending a duplicate day.
    if dates and dates[-1] == today.isoformat():
        closes[-1] = spot.rate
    else:
        dates.append(today.isoformat())
        closes.append(spot.rate)

    stats = compute_stats(closes)
    model = fit_trend_model(closes, drift_shrink=config.drift_shrink)
    payday, deadline, days_left, total_window = compute_window(today, config.payday_day, config.flex_days)
    decision = decide(
        stats,
        model,
        days_left,
        deadline.isoformat(),
        total_window,
        risk_aversion=config.risk_aversion,
        good_level_percentile=config.alert_percentile,
    )

    try:
        quotes = fx_data.fetch_provider_quotes(config.send_amount)
    except fx_data.DataUnavailable as exc:
        print(f"warning: provider feed unavailable ({exc})", file=sys.stderr)
        quotes = []

    state = load_state()
    preliminary = provider_module.build_report(quotes, stats.spot, config.send_amount)
    baselines = record_markups(state, preliminary, today.isoformat())
    report = provider_module.build_report(quotes, stats.spot, config.send_amount, baselines)

    backtest = run_backtest(
        dates,
        closes,
        payday=config.payday_day,
        flex_days=config.flex_days,
        risk_aversion=config.risk_aversion,
        send_amount=config.send_amount,
        good_level_percentile=config.alert_percentile,
    )
    events = load_events()
    alerts = alert_reasons(stats, decision, report, config, state, today)

    # --- act ---
    mine = report.find(config.current_provider)
    summary = (
        f"spot {stats.spot:.3f} | {decision.verdict} (edge {decision.edge_pct:+.2f}%, "
        f"{days_left}d left, deadline {deadline}) | best {report.best.display_name if report.best else 'n/a'}"
        f" ₹{inr(report.best.quote.received_inr) if report.best else 'n/a'}"
    )

    if args.mode == "alert" and not alerts:
        print(f"no alert conditions met — staying quiet. {summary}")
        save_state(state)
        return 0

    # --- rate-change gate (alert mode bypasses when genuine alerts exist) ---
    is_genuine_alert = args.mode == "alert" and bool(alerts)
    spot_value = stats.spot
    if not is_genuine_alert and not email_thread.has_rate_changed(
        "usd_inr", spot_value, threshold_pct=0.1, key="last_rate"
    ):
        print(
            f"Rate gate: spot ₹{spot_value:.3f} has not moved >= 0.1% since last email "
            f"— skipping. {summary}"
        )
        save_state(state)
        return 0

    try:
        fx_view = fx_outlook.forecast(closes)
    except Exception as exc:  # the outlook is an extra; never let it cost the brief
        print(f"warning: FX outlook skipped ({exc})", file=sys.stderr)
        fx_view = None
    parts = brief_lines(spot, stats, decision, report, backtest, events, config, alerts, fx_view,
                        target=send_target(closes, config.alert_percentile), payday=payday, today=today)
    html, text = build_html(parts, decision), build_text(parts)

    if args.mode == "dry-run":
        Path("preview.html").write_text(html)
        Path("preview.txt").write_text(text)
        print(text)
        print(summary)
        print("\n".join(f"  · {line}" for line in decision.rationale))
        print("\nbacktest:")
        print("\n".join(f"  · {line}" for line in backtest.summary_lines()))
        if report.warnings:
            print("\nwarnings:")
            print("\n".join(f"  ! {w}" for w in report.warnings))
        print(f"\nalerts: {alerts or 'none'}")
        print("\nwrote preview.html and preview.txt")
        return 0

    send_email(config, subject_line(stats, decision, report, alerts), html, text)

    append_history(
        {
            "date": today.isoformat(),
            "spot": round(stats.spot, 4),
            "verdict": decision.verdict,
            "score": decision.score,
            "reservation_rate": round(decision.reservation_rate, 4),
            "edge_pct": round(decision.edge_pct, 4),
            "best_provider": report.best.display_name if report.best else "",
            "best_received_inr": round(report.best.quote.received_inr, 2) if report.best else "",
            "current_provider_received_inr": round(mine.quote.received_inr, 2) if mine else "",
            "days_left": days_left,
        }
    )
    state["last_digest_date" if not alerts else "last_alert_date"] = today.isoformat()
    if alerts:
        state["last_digest_date"] = today.isoformat()
    state["last_digest_spot"] = round(stats.spot, 4)
    save_state(state)
    # Persist spot rate for next run's change gate.
    email_thread.record_rate("usd_inr", stats.spot, key="last_rate")
    print(f"sent to {len(config.receivers)} recipient(s) — {summary}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
