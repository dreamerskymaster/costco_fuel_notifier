"""Walk-forward measurements behind docs/model-report-2026-12.md.

No lookahead: every forecast uses only observations available at that point,
and a model is trained only on rows whose outcome had already happened.
Run from the repo root (needs the 5-year USD/INR cache and EIA cache, which any
dry-run or `python us_fuel_forecast.py` fills):

    .venv/bin/python scripts/measure_models.py        (Windows: .venv\\Scripts\\python)

Gas daily
    "recorded" is the live, self-graded log in data/predictions.csv. Variants are
    replayed on exactly the same graded (today_price -> actual) pairs; a 3-day
    median uses only prices logged on or before the day the call was made.
Gas weekly
    the deployed EIA model's own expanding-window record and the direction gate.
USD/INR
    the cached 5-year ECB series (data/cache/pair_history_5y.json): direction with
    and without the label embargo, 80% range coverage for the old, Part B and
    current bands on the same origins, and the timing rule.
"""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import fx_outlook  # noqa: E402
import ml_core  # noqa: E402

PRED_CSV = ROOT / "data" / "predictions.csv"
PAIR_CACHE = ROOT / "data" / "cache" / "pair_history_5y.json"


# --------------------------------------------------------------------------- gas daily

def _graded_rows() -> list[dict]:
    with PRED_CSV.open(encoding="utf-8", errors="replace") as f:
        return [r for r in csv.DictReader(f) if r["actual"]]


def gas_daily_recorded() -> dict:
    rows = _graded_rows()
    moves = np.array([(float(r["actual"]) - float(r["today_price"])) * 100 for r in rows])
    return {"n": len(rows),
            "direction": float(np.mean([r["dir_pred"] == r["dir_actual"] for r in rows])),
            "flat_baseline": float(np.mean(np.abs(moves) < 1.0)),
            "mae": float(np.mean([abs(float(r["error_c"])) for r in rows])),
            "persistence_mae": float(np.mean(np.abs(moves))),
            "coverage": float(np.mean([r["in_range"] == "True" for r in rows]))}


def gas_daily_replay(point: str, band: str, level: float = 0.90, floor: float = 2.0,
                     prior: float = 10.0, window: int = 30, min_graded: int = 10) -> dict:
    """Replay one predictor on the graded pairs.

    point: "today" (persistence) or "median3" (median of the last 3 logged prices).
    band:  "conformal" (ml_core.conformal_quantile of past residuals at `level`) or
           "quantile90" (the rule live in Nov 2026: np.quantile of |moves|).
    """
    rows = sorted(csv.DictReader(PRED_CSV.open(encoding="utf-8", errors="replace")), key=lambda r: r["made_on"])
    price: dict[str, float] = {}
    for r in rows:
        price.setdefault(r["made_on"], float(r["today_price"]))
        if r["actual"]:
            price.setdefault(r["target"], float(r["actual"]))
    residuals, cover, errs = [], [], []
    for r in rows:
        if not r["actual"]:
            continue
        if point == "today":
            p = float(r["today_price"])
        else:
            known = sorted(d for d in price if d <= r["made_on"])
            p = float(np.median([price[d] for d in known[-3:]]))
        if len(residuals) < min_graded:
            half = prior
        elif band == "conformal":
            half = max(ml_core.conformal_quantile(residuals[-window:], level), floor)
        else:
            half = max(float(np.quantile(np.abs(residuals[-window:]), 0.90)), floor)
        e = (float(r["actual"]) - p) * 100
        cover.append(abs(e) <= half + 1e-9)
        errs.append(abs(e))
        residuals.append(e)
    return {"n": len(errs), "mae": float(np.mean(errs)), "coverage": float(np.mean(cover))}


# --------------------------------------------------------------------------- gas weekly

def gas_weekly() -> dict:
    import us_fuel_forecast as u
    o = u.forecast()
    return {"n": o.wf.n, "hit": float(o.wf.hit_rate), "base": float(o.wf.base_hit_rate),
            "skill": float(o.wf.skill), "gate": ml_core.has_direction_edge(o.wf), "week": o.week.isoformat()}


# --------------------------------------------------------------------------- USD/INR

def _fx_series():
    payload = json.loads(PAIR_CACHE.read_text())
    return payload["dates"], np.asarray(payload["closes"], dtype=float)


def _fx_features(L: np.ndarray, t: int, extra: bool) -> list[float]:
    base = fx_outlook._features(L, t)
    if not extra:
        return base
    rets = np.diff(L[t - 20:t + 1])
    return base + [L[t] - L[t - 10], L[t] - L[t - 44], float(rets.std()), float((t % 31) + 1) / 31.0]


def fx_direction(closes: np.ndarray, extra: bool = False, purged: bool = True) -> dict:
    L = np.log(closes)
    out = {}
    for label, H in fx_outlook.HORIZONS.items():
        rows = range(130, len(L) - H)
        X = np.array([_fx_features(L, t, extra) for t in rows])
        y = np.array([float(L[t + H] > L[t]) for t in rows])
        start = fx_outlook.EVAL_FROM_ROW
        wf = ml_core.walk_forward(X, y, start, step=H, l2=5.0, sample=np.arange(start, len(y), H),
                                  horizon=H if purged else 1)
        out[label] = {"n": wf.n, "hit": float(wf.hit_rate), "base": float(wf.base_hit_rate),
                      "margin": float(wf.direction_margin), "gate": ml_core.has_direction_edge(wf)}
    return out


def _old_band(L, t, H):
    moves = (L[H:t + 1] - L[:t + 1 - H])[-750:]
    return tuple(np.quantile(moves, [0.1, 0.9]))


def _part_b_band(L, t, H):
    moves = (L[H:t + 1] - L[:t + 1 - H])[-750:]
    w = L[max(0, t - 59):t + 1]
    centre = np.polyfit(np.arange(len(w)), w, 1)[0] * H
    half = ml_core.conformal_quantile(moves - moves.mean(), 0.85)
    return min(centre - half, 0.0), max(centre + half, 0.0)


def fx_range(closes: np.ndarray) -> dict:
    """80% range coverage on the origins the direction test scores (row 500 on)."""
    L = np.log(closes)
    first = 130 + fx_outlook.EVAL_FROM_ROW
    out = {}
    for label, H in fx_outlook.HORIZONS.items():
        cur = fx_outlook.calibrated_range(L, H).covered
        res = {}
        for name, fn in (("old 10/90", _old_band), ("Part B", _part_b_band), ("current", None)):
            for origins, step in (("daily", 1), ("non-overlapping", H)):
                ts = range(first, len(L) - H, step)
                if fn is None:
                    hits = [cur[t] for t in ts]
                else:
                    hits = []
                    for t in ts:
                        lo, hi = fn(L, t, H)
                        hits.append(float(lo <= L[t + H] - L[t] <= hi))
                res[f"{name} {origins}"] = (round(float(np.mean(hits)), 3), len(hits))
        out[label] = res
    return out


def fx_timing() -> dict:
    from fx_backtest import run_backtest
    dates, closes = _fx_series()
    result = {}
    for rule in ("percentile", "model"):
        r = run_backtest(dates, list(closes), rule=rule, min_history=300)
        result[rule] = {"n": r.n, "gain_mo": round(float(r.inr_gain_per_month), 1), "wins": r.wins,
                        "losses": r.losses, "capture": round(float(r.mean_capture_ratio), 1),
                        "payday_capture": round(float(r.naive_capture_ratio), 1)}
    return result


def main() -> None:
    print("## Gas daily (tomorrow's cheapest Norwalk price)")
    print("recorded live                 :", gas_daily_recorded())
    print("today + live 90th-pct band    :", gas_daily_replay("today", "quantile90", prior=6.0))
    print("today + conformal 80%         :", gas_daily_replay("today", "conformal", level=0.80))
    print("today + conformal 90% (kept)  :", gas_daily_replay("today", "conformal", level=0.90))
    print("3-day median + conformal 90%  :", gas_daily_replay("median3", "conformal", level=0.90))
    print("\n## Gas weekly")
    print(gas_weekly())
    _, closes = _fx_series()
    print(f"\n## USD/INR direction ({len(closes)} ECB closes)")
    for tag, kw in (("leaky (Part A/B)", dict(purged=False)), ("purged", {}),
                    ("purged + extra features", dict(extra=True))):
        print(tag, fx_direction(closes, **kw))
    print("\n## USD/INR 80% range coverage (share, windows)")
    for label, res in fx_range(closes).items():
        print(label, res)
    print("\n## USD/INR timing rule vs payday")
    for rule, result in fx_timing().items():
        print(rule, result)


if __name__ == "__main__":
    main()
