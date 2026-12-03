"""Walk-forward measurements behind docs/model-report-2026-12.md.

No lookahead: every forecast uses only observations available at that point.
Run from the repo root:  .venv\\Scripts\\python scripts\\measure_models.py

Gas daily
    "before" is the self-graded log in data/predictions.csv (the live record).
    Both variants are also replayed over the same daily cheapest-Norwalk series so
    the after-change range is measured on exactly the same walk-forward test.
Gas weekly
    the deployed EIA model's own expanding-window record.
USD/INR
    the cached 5-year ECB series (data/cache/pair_history_5y.json): direction,
    80% range coverage, the timing rule, and a cheap extra-feature trial.
"""

from __future__ import annotations

import csv
import json
import math
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
PRED_CSV = ROOT / "data" / "predictions.csv"
STATION_CSV = ROOT / "data" / "us_station_history.csv"
PAIR_CACHE = ROOT / "data" / "cache" / "pair_history_5y.json"


# --------------------------------------------------------------------------- helpers

def conformal_quantile(values, level: float) -> float:
    """Split-conformal quantile of |values| (finite-sample corrected, upward)."""
    a = np.sort(np.abs(np.asarray(values, dtype=float)))
    if not len(a):
        return 0.0
    rank = math.ceil((len(a) + 1) * level)
    return float(a[min(rank, len(a)) - 1])


def gas_daily_recorded_before() -> dict:
    rows = [r for r in csv.DictReader(PRED_CSV.open(encoding="utf-8", errors="replace")) if r["actual"]]
    dir_right = np.mean([r["dir_pred"] == r["dir_actual"] for r in rows])
    moves = np.array([(float(r["actual"]) - float(r["today_price"])) * 100 for r in rows])
    baseline = np.mean(np.abs(moves) < 1.0)
    mae = np.mean([abs(float(r["error_c"])) for r in rows])
    persistence = np.mean(np.abs(moves))
    coverage = np.mean([r["in_range"] == "True" for r in rows])
    return {"n": len(rows), "direction": float(dir_right), "baseline": float(baseline),
            "mae": float(mae), "persistence": float(persistence), "coverage": float(coverage)}


def _price_series() -> np.ndarray:
    """Daily cheapest Norwalk price reconstructed from the graded prediction log."""
    rows = [r for r in csv.DictReader(PRED_CSV.open(encoding="utf-8", errors="replace")) if r["actual"]]
    return np.array([float(rows[0]["today_price"])] + [float(r["actual"]) for r in rows])


def gas_daily_replay(prices: np.ndarray, robust: bool, level: float, floor: float,
                     window: int = 30, prior: float = 10.0, min_graded: int = 10,
                     conformal: bool = True) -> dict:
    """Replay a predictor variant day by day; no lookahead in the range."""
    residuals: list[float] = []
    cover, errs = [], []
    for t in range(len(prices) - 1):
        recent = prices[max(0, t - 2): t + 1] if robust else prices[t: t + 1]
        point = float(np.median(recent))
        actual = float(prices[t + 1])
        if len(residuals) < min_graded:
            half = prior
        elif conformal:
            half = max(conformal_quantile(residuals[-window:], level), floor)
        else:
            half = max(float(np.quantile(np.abs(residuals[-window:]), level)), floor)
        cover.append(abs(actual - point) * 100 <= half)
        errs.append(abs(actual - point) * 100)
        residuals.append((actual - point) * 100)
    return {"mae": float(np.mean(errs)), "coverage": float(np.mean(cover))}


def gas_daily_baseline(prices: np.ndarray) -> dict:
    moves = np.diff(prices) * 100
    return {"mae": float(np.mean(np.abs(moves))),
            "direction": float(np.mean(np.abs(moves) < 1.0))}


def gas_weekly() -> dict:
    import us_fuel_forecast as u
    o = u.forecast()
    return {"n": o.wf.n, "hit": float(o.wf.hit_rate), "base": float(o.wf.base_hit_rate),
            "skill": float(o.wf.skill), "week": o.week.isoformat()}


def _fx_series():
    payload = json.loads(PAIR_CACHE.read_text())
    return payload["dates"], np.asarray(payload["closes"], dtype=float)


def fx_direction_and_range(closes: np.ndarray, extra: bool = False) -> dict:
    import fx_outlook
    import ml_core
    L = np.log(closes)
    out = {}
    for label, H in fx_outlook.HORIZONS.items():
        rows = range(130, len(L) - H)
        X = np.array([_fx_features(L, t, extra) for t in rows])
        y = np.array([float(L[t + H] > L[t]) for t in rows])
        start = fx_outlook.EVAL_FROM_ROW
        wf = ml_core.walk_forward(X, y, start, step=H, l2=5.0,
                                  sample=np.arange(start, len(y), H))
        # Range coverage walk-forward: before = spot-centred 10/90 quantiles,
        # after = trend-centred conformal band on detrended moves.
        before, after = [], []
        for t in range(start, len(L) - H, H):
            moves = (L[H:t + 1] - L[:t + 1 - H])[-fx_outlook.RANGE_LOOKBACK:]
            if len(moves) < 50:
                continue
            realised = L[t + H] - L[t]
            lo, hi = np.quantile(moves, [0.1, 0.9])
            before.append(lo <= realised <= hi)
            y60 = L[max(0, t - 59):t + 1]
            slope = np.polyfit(np.arange(len(y60)), y60, 1)[0]
            centre = slope * H
            dev = moves - moves.mean()
            half = conformal_quantile(dev, 0.85)
            after.append(centre - half <= realised <= centre + half)
        out[label] = {
            "n": wf.n,
            "hit": float(wf.hit_rate),
            "base": float(wf.base_hit_rate),
            "margin": float(wf.hit_rate - wf.base_hit_rate),
            "skill": float(wf.skill),
            "coverage_before": float(np.mean(before)),
            "coverage_after": float(np.mean(after)),
            "windows": len(before),
        }
    return out


def _fx_features(L: np.ndarray, t: int, extra: bool) -> list[float]:
    import fx_outlook
    base = fx_outlook._features(L, t)
    if not extra:
        return base
    rets = np.diff(L[t - 20:t + 1])
    return base + [L[t] - L[t - 10], L[t] - L[t - 44], float(rets.std()),
                   float((t % 31) + 1) / 31.0]


def fx_timing() -> dict:
    from fx_backtest import run_backtest
    dates, closes = _fx_series()
    result = {}
    for rule in ("percentile", "model"):
        r = run_backtest(dates, list(closes), rule=rule, min_history=300)
        result[rule] = {"n": r.n, "gain_mo": float(r.inr_gain_per_month),
                        "wins": r.wins, "losses": r.losses,
                        "capture": float(r.mean_capture_ratio),
                        "naive_capture": float(r.naive_capture_ratio)}
    return result


def main() -> None:
    prices = _price_series()
    print("## Gas daily")
    print("recorded before:", gas_daily_recorded_before())
    print("replay before  :", gas_daily_replay(prices, robust=False, level=0.90, floor=2.0,
                                               prior=6.0, conformal=False))
    print("baseline       :", gas_daily_baseline(prices))
    print("replay after   :", gas_daily_replay(prices, robust=True, level=0.90, floor=2.0,
                                               prior=10.0))
    print("\n## Gas weekly")
    print(gas_weekly())
    print("\n## USD/INR direction + range")
    _, closes = _fx_series()
    for label, result in fx_direction_and_range(closes).items():
        print(label, result)
    print("\n## USD/INR extra features (kept only if the edge gate passes)")
    for label, result in fx_direction_and_range(closes, extra=True).items():
        print(label, {k: result[k] for k in ("n", "hit", "base", "margin", "skill")})
    print("\n## USD/INR timing rule")
    for rule, result in fx_timing().items():
        print(rule, result)


if __name__ == "__main__":
    main()
