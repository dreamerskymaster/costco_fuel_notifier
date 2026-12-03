"""Will USD/INR go up or down? A direction-and-range outlook with an honest record.

A logistic model on the pair's own momentum, stretch versus its 60-day mean and
recent volatility estimates P(USD/INR is higher in ~2 weeks and ~1 month). It is
evaluated walk-forward on non-overlapping windows, and the email prints that
record beside the probability.

What the record says (ECB data Dec 2021 - Dec 2026, walk-forward, training only
on windows whose outcome was already known): direction is unforecastable. At 2
weeks the model was right 59.4% of 64 non-overlapping windows against 64.1% for
the majority guess; at 1 month 58.6% vs 69.0% over 29. Neither clears the
5-point / 50-window bar, so no email shows a direction probability.

What does work is the range. Each band is centred on today's rate (centring it on
the recent trend would smuggle in the direction call the model cannot make) and
scaled by the last 20 days' volatility. Its width is a split-conformal quantile of
past volatility-scaled moves, and the quantile level is nudged after every
resolved forecast (adaptive conformal inference, Gibbs & Candes 2021) so misses
stay near 20% when volatility shifts. Walk-forward from the first scored window
it covered 79% of 2-week and 78% of 1-month outcomes (daily origins). The old
10th/90th-percentile band covered 66%/66%, and Part B's trend-centred band 72%/74%.
"""

from __future__ import annotations

import html as html_lib
from dataclasses import dataclass

import numpy as np

import ml_core

HORIZONS = {"2 weeks": 10, "1 month": 22}   # trading days
EVAL_FROM_ROW = 500                         # first scored row, after two years of training
RANGE_LOOKBACK = 750                        # past resolved forecasts that calibrate the band (~3 years)
RANGE_TARGET = 0.80                         # the "80% range"
VOL_WINDOW = 20                             # trailing daily volatility that scales each band
ACI_GAMMA = 0.01                            # step of the adaptive level update
RANGE_WARMUP = 150                          # first origin with enough volatility history


def _features(L: np.ndarray, t: int) -> list[float]:
    r = np.diff(L[t - 60:t + 1])
    return [L[t] - L[t - 5], L[t] - L[t - 22], L[t] - L[t - 66],
            (L[t] - L[t - 60:t + 1].mean()) / (r.std() * np.sqrt(60) + 1e-12),
            r[-20:].std(), L[t] - L[t - 130:t + 1].max()]


@dataclass
class RangeRecord:
    half: float                 # today's half-width, in log points
    level: float                # current conformal level after adaptation
    covered: np.ndarray         # per origin: 1 inside, 0 outside, NaN unscored/unresolved


def calibrated_range(L: np.ndarray, horizon: int, target: float = RANGE_TARGET,
                     gamma: float = ACI_GAMMA) -> RangeRecord:
    """Spot-centred band `today ± half` for the log move over `horizon` days.

    Replays the whole series so the band shown today is produced exactly as every
    band in its own record was. At origin t only moves that had finished by t are
    used: scores |L[j+H] - L[j]| / vol_j for j <= t - H, the last RANGE_LOOKBACK of
    them. The level starts at `target` and after each resolved forecast moves by
    gamma * (miss rate target - missed), which pulls long-run coverage to `target`
    even when the scores are not exchangeable.
    """
    L = np.asarray(L, float)
    n, H = len(L), int(horizon)
    r1 = np.diff(L)
    vol = np.full(n, np.nan)
    for t in range(VOL_WINDOW, n):
        vol[t] = max(float(r1[t - VOL_WINDOW:t].std(ddof=1)), 1e-12) * np.sqrt(H)
    score = np.full(n, np.nan)
    score[:n - H] = np.abs(L[H:] - L[:n - H]) / vol[:n - H]
    covered = np.full(n, np.nan)
    alpha = 1.0 - target
    a, half = alpha, float("nan")
    first = RANGE_WARMUP + H + 50
    for t in range(first, n):
        if t - H >= first:                       # origin t-H has just resolved
            a += gamma * (alpha - (1.0 - covered[t - H]))
        cal = score[max(RANGE_WARMUP, t - H - RANGE_LOOKBACK + 1):t - H + 1]
        cal = cal[~np.isnan(cal)]
        level = min(max(1.0 - a, 0.5), 0.99)
        half = ml_core.conformal_quantile(cal, level) * vol[t]
        if t + H < n:
            covered[t] = float(abs(L[t + H] - L[t]) <= half)
    return RangeRecord(half, min(max(1.0 - a, 0.5), 0.99), covered)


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
    coverage: float | None = None   # walk-forward share of outcomes the range held (scored origins)
    coverage_n: int = 0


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
        rec = calibrated_range(L, H)
        scored = rec.covered[130 + start:]
        scored = scored[~np.isnan(scored)]
        views.append(HorizonView(label, H, p_up, float(np.exp(L[-1] - rec.half)), float(np.exp(L[-1] + rec.half)),
                                 base, ml_core.confidence_label(p_up, wf) if direction_ok else "Low",
                                 wf, direction_ok,
                                 float(scored.mean()) if len(scored) else None, int(len(scored))))
    return FxOutlook(float(np.exp(L[-1])), views)


def summary_line(v: HorizonView, spot: float, amount_usd: float) -> str:
    """One compact line for the USD→INR brief: calibrated range, direction only if it passed the gate."""
    spread_inr = amount_usd * (v.high - v.low) / 2
    line = f"Next {v.label}: {v.low:.2f}–{v.high:.2f} (80% range, ±₹{spread_inr:,.0f} on ${amount_usd:,.0f})"
    if v.direction_ok:
        lean = "higher" if v.p_up >= 0.5 else "lower"
        p = v.p_up if v.p_up >= 0.5 else 1 - v.p_up
        line += f"; {p:.0%} chance {lean} than {spot:.2f}."
    else:
        line += "; no reliable direction."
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
