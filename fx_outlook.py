"""Will USD/INR go up or down? A direction-and-range outlook with an honest record.

A logistic model on the pair's own momentum, stretch versus its 60-day mean and
recent volatility estimates P(USD/INR is higher in ~2 weeks and ~1 month). It is
evaluated walk-forward on non-overlapping windows, and the email prints that
record beside the probability.

What the record says (ECB data 2021-2026, scored walk-forward): direction is close
to unforecastable. At 2 weeks the model was right 66.2% of 65 non-overlapping
windows against 64.6% for the majority guess (+1.5 points); at 1 month it was
worse than the majority (69.0% vs 72.4%, 29 windows). Neither clears the
5-point / 50-window bar, so the email shows no direction probability at all.

What does work is the range: a split-conformal band on de-meaned moves, centred
on the local trend, covered 82% of 2-week and 80% of 1-month outcomes walk-forward.
An earlier spot-centred 10th/90th-percentile band covered only 78% and 66%. So
the email leads with the calibrated range and says plainly when there is no
reliable direction.
"""

from __future__ import annotations

import html as html_lib
from dataclasses import dataclass

import numpy as np

import ml_core

HORIZONS = {"2 weeks": 10, "1 month": 22}   # trading days
RANGE_LOOKBACK = 750                        # ~3 years of daily closes
EVAL_FROM_ROW = 500                         # first scored row, after two years of training
RANGE_QUANTILE = 0.85                       # conformal band on detrended moves
TREND_LOOKBACK = 60                         # local slope used to centre the range


def _features(L: np.ndarray, t: int) -> list[float]:
    r = np.diff(L[t - 60:t + 1])
    return [L[t] - L[t - 5], L[t] - L[t - 22], L[t] - L[t - 66],
            (L[t] - L[t - 60:t + 1].mean()) / (r.std() * np.sqrt(60) + 1e-12),
            r[-20:].std(), L[t] - L[t - 130:t + 1].max()]


def _trend_move(L: np.ndarray, t: int, horizon: int) -> float:
    """Local log drift over `horizon` days, from a line fitted to the last 60 closes."""
    window = L[max(0, t - TREND_LOOKBACK + 1):t + 1]
    slope = np.polyfit(np.arange(len(window)), window, 1)[0]
    return float(slope * horizon)


def _band(L: np.ndarray, t: int, horizon: int) -> tuple[float, float]:
    """Calibrated log-change band around the local trend.

    Realised H-day moves are de-meaned and turned into a split-conformal band at
    `RANGE_QUANTILE`; the band is re-centred on the local trend instead of today's
    spot. Walk-forward this covers 82% at 2 weeks and 80% at 1 month (the old
    spot-centred 10/90 band covered 78% and 66%).
    """
    moves = (L[horizon:t + 1] - L[:t + 1 - horizon])[-RANGE_LOOKBACK:]
    centre = _trend_move(L, t, horizon)
    half = ml_core.conformal_quantile(moves - moves.mean(), RANGE_QUANTILE)
    return centre - half, centre + half


@dataclass
class HorizonView:
    label: str
    days: int
    p_up: float
    low: float                 # lower edge of the calibrated 80% range
    high: float                # upper edge of the calibrated 80% range
    base_rate: float           # share of past windows in which USD/INR rose
    confidence: str
    wf: ml_core.WalkForward
    direction_ok: bool = False  # passes the 5-point / 50-window edge gate


@dataclass
class FxOutlook:
    spot: float
    views: list[HorizonView]


def forecast(closes: list[float]) -> FxOutlook | None:
    """Outlook from a daily close series (oldest first). None if there is too little history."""
    L = np.log(np.asarray(closes, float))
    if len(L) < 130 + EVAL_FROM_ROW + 60:
        return None
    views = []
    for label, H in HORIZONS.items():
        rows = range(130, len(L) - H)
        X = np.array([_features(L, t) for t in rows])
        y = np.array([float(L[t + H] > L[t]) for t in rows])
        start = EVAL_FROM_ROW
        wf = ml_core.walk_forward(X, y, start, step=H, l2=5.0, sample=np.arange(start, len(y), H), horizon=H)
        p_model = float(ml_core.predict_logit(wf.weights, wf.scaler(np.array([_features(L, len(L) - 1)])))[0])
        # A direction is shown only when the 5-point / 50-window edge gate passes;
        # otherwise the email leads with the range and says there is no direction.
        direction_ok = ml_core.has_direction_edge(wf)
        base = float(y[-RANGE_LOOKBACK:].mean())
        p_up = p_model if direction_ok else base
        lo, hi = _band(L, len(L) - 1, H)
        # Keep today's level inside the displayed range: a band entirely above spot
        # would read as a prediction rather than a range.
        lo, hi = min(lo, 0.0), max(hi, 0.0)
        views.append(HorizonView(label, H, p_up, float(np.exp(L[-1] + lo)), float(np.exp(L[-1] + hi)),
                                 base, ml_core.confidence_label(p_up, wf) if direction_ok else "Low",
                                 wf, direction_ok))
    return FxOutlook(float(np.exp(L[-1])), views)


def summary_line(v: HorizonView, spot: float, amount_usd: float) -> str:
    """One compact line: calibrated range, with a direction only if it passed the gate."""
    spread_inr = amount_usd * (v.high - v.low) / 2
    line = f"{v.label}: {v.low:.2f}–{v.high:.2f} (±₹{spread_inr:,.0f})"
    if v.direction_ok:
        lean = "higher" if v.p_up >= 0.5 else "lower"
        p = v.p_up if v.p_up >= 0.5 else 1 - v.p_up
        line += f", {p:.0%} chance {lean} than {spot:.2f}."
    else:
        line += ", no reliable direction."
    return line


def outlook_lines(o: FxOutlook, amount_usd: float, direction: str = "usd_to_inr") -> list[str]:
    """Email lines. `direction` frames the advice: who gains when USD/INR rises."""
    lines = []
    for v in o.views:
        spread_inr = amount_usd * (v.high - v.low) / 2
        line = (f"In {v.label}: 80% range {v.low:.2f}–{v.high:.2f} "
                f"(±₹{spread_inr:,.0f} on ${amount_usd:,.0f})")
        if v.direction_ok:
            lean = "higher" if v.p_up >= 0.5 else "lower"
            p = v.p_up if v.p_up >= 0.5 else 1 - v.p_up
            line += f"; {p:.0%} chance USD/INR is {lean} than {o.spot:.2f}."
        else:
            line += "; no reliable direction."
        lines.append(line)
    v = o.views[0]
    if not v.direction_ok:
        if direction == "usd_to_inr":
            gist = ("The only dependable pattern is the rupee's slow slide, which slightly favours waiting, "
                    "but the range above dwarfs it. Pick the best provider and send on schedule.")
        else:
            gist = ("The rupee's slow slide means dollars tend to get dearer, not cheaper, so waiting "
                    "for a better rate usually costs money. Send on day one.")
        lines.append(gist)
    lines.append(
        f"Model record (non-overlapping {v.label} windows): right {v.wf.hit_rate:.0%} of {v.wf.n} vs "
        f"{v.wf.base_hit_rate:.0%} for always guessing the usual direction — "
        + ("a real edge." if v.direction_ok else "below the 5-point edge bar, so no direction is shown.")
    )
    return lines


def outlook_html(o: FxOutlook, amount_usd: float, direction: str = "usd_to_inr", muted: str = "#64748b") -> str:
    lines = outlook_lines(o, amount_usd, direction)
    body = "".join(f"<div style='margin:0 0 6px 0;'>{html_lib.escape(line)}</div>" for line in lines[:-1])
    return (f"{body}<div style='margin-top:6px;font-size:11px;color:{muted};'>{html_lib.escape(lines[-1])} "
            f"Ranges are calibrated walk-forward and held ~80% of outcomes in testing.</div>")
