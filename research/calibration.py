"""Level 2 — Empirical calibration learner.

Replaces static "edge = model_prob - market_price" with a learned curve:
given the edge our strategies REPORTED at entry, what is the empirical
probability the bet actually won?

Why: static strategies (calibration_fade, event_arb) report edge under
their own assumptions. The 3-day data already shows edge 10-50% has 0/5
win rate — i.e. our reported edge in that band is anti-signal, not signal.
Fit an isotonic curve to map reported-edge → calibrated-edge, then use
the calibrated value in sizing + filtering.

Pattern: scikit-learn IsotonicRegression. Outputs a JSON model + summary
table the dashboard can render. Re-fit nightly (or on demand) as data grows.
"""

import json
import os
import sqlite3
from dataclasses import dataclass

import numpy as np
from sklearn.isotonic import IsotonicRegression

DB_PATH = os.path.join(os.path.dirname(__file__), "..", "data", "polymarket.db")
MODEL_PATH = os.path.join(os.path.dirname(__file__), "calibration_model.json")

MIN_SAMPLES = 30   # don't trust the curve until we have this many settled trades
BINS = [(-1.0, -0.05), (-0.05, -0.01), (-0.01, 0.01),
        (0.01, 0.03), (0.03, 0.05), (0.05, 0.10),
        (0.10, 0.20), (0.20, 0.50), (0.50, 2.0)]


@dataclass
class CalibrationFit:
    n: int
    fit_ts: str
    bins: list[dict]          # [{lo, hi, n, wins, wr}, ...]
    isotonic_x: list[float]   # input edge values (sorted)
    isotonic_y: list[float]   # calibrated win-prob
    enough_data: bool

    def to_dict(self) -> dict:
        return {
            "n": self.n,
            "fit_ts": self.fit_ts,
            "bins": self.bins,
            "isotonic_x": self.isotonic_x,
            "isotonic_y": self.isotonic_y,
            "enough_data": self.enough_data,
            "min_samples": MIN_SAMPLES,
        }


def _load_settled_trades(conn: sqlite3.Connection) -> list[tuple[float, int]]:
    """Return list of (edge_at_entry, won_int) for trades that settled.

    'pruned' is excluded — admin actions, not trading outcomes.
    """
    rows = conn.execute(
        "SELECT edge_at_entry, status FROM trades "
        "WHERE status IN ('won','lost') AND edge_at_entry IS NOT NULL"
    ).fetchall()
    return [(r[0], 1 if r[1] == "won" else 0) for r in rows]


def fit(conn: sqlite3.Connection) -> CalibrationFit:
    from datetime import datetime, timezone, timedelta
    TZ_BKK = timezone(timedelta(hours=7))

    data = _load_settled_trades(conn)
    n = len(data)
    enough = n >= MIN_SAMPLES

    # Bin summary (always computed — gives Jig a readable table even pre-fit)
    bins_out = []
    for lo, hi in BINS:
        bucket = [(e, w) for e, w in data if lo <= e < hi]
        bn = len(bucket)
        bwins = sum(w for _, w in bucket)
        bins_out.append({
            "lo": lo, "hi": hi,
            "n": bn,
            "wins": bwins,
            "wr": (bwins / bn) if bn else None,
        })

    # Isotonic only if we have enough data
    iso_x, iso_y = [], []
    if enough:
        x = np.array([e for e, _ in data], dtype=float)
        y = np.array([w for _, w in data], dtype=float)
        iso = IsotonicRegression(out_of_bounds="clip", increasing="auto")
        iso.fit(x, y)
        # Sample 50 evenly-spaced points across the observed range
        x_min, x_max = x.min(), x.max()
        grid = np.linspace(x_min, x_max, 50)
        iso_x = grid.tolist()
        iso_y = iso.predict(grid).tolist()

    return CalibrationFit(
        n=n,
        fit_ts=datetime.now(TZ_BKK).isoformat(timespec="seconds"),
        bins=bins_out,
        isotonic_x=iso_x,
        isotonic_y=iso_y,
        enough_data=enough,
    )


def save(fit_obj: CalibrationFit, path: str = MODEL_PATH) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(fit_obj.to_dict(), f, indent=2)


def load(path: str = MODEL_PATH) -> dict | None:
    if not os.path.exists(path):
        return None
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def calibrated_winrate(reported_edge: float, model: dict | None = None) -> float | None:
    """Map a reported edge to empirical P(win). Returns None if no fit yet
    or insufficient data — caller should fall back to raw edge."""
    if model is None:
        model = load()
    if model is None or not model.get("enough_data"):
        return None
    xs = model["isotonic_x"]
    ys = model["isotonic_y"]
    if not xs:
        return None
    # Clamp to observed range, then linear-interp between grid points
    if reported_edge <= xs[0]:
        return ys[0]
    if reported_edge >= xs[-1]:
        return ys[-1]
    return float(np.interp(reported_edge, xs, ys))


def main():
    conn = sqlite3.connect(DB_PATH)
    fit_obj = fit(conn)
    conn.close()
    save(fit_obj)

    print(f"Calibration fit — n={fit_obj.n} (min {MIN_SAMPLES}) "
          f"{'OK' if fit_obj.enough_data else 'INSUFFICIENT'}")
    print()
    print(f"  {'Band':>12}  {'n':>4}  {'won':>4}  {'WR':>6}")
    print(f"  {'-'*12}  {'-'*4}  {'-'*4}  {'-'*6}")
    for b in fit_obj.bins:
        wr_str = f"{b['wr']*100:.1f}%" if b["wr"] is not None else "  --"
        label = f"{int(b['lo']*100):+d}..{int(b['hi']*100):+d}%"
        print(f"  {label:>12}  {b['n']:>4}  {b['wins']:>4}  {wr_str:>6}")
    if fit_obj.enough_data:
        print()
        print(f"  Isotonic grid: {len(fit_obj.isotonic_x)} points, "
              f"x [{fit_obj.isotonic_x[0]:.3f}, {fit_obj.isotonic_x[-1]:.3f}], "
              f"y [{min(fit_obj.isotonic_y):.3f}, {max(fit_obj.isotonic_y):.3f}]")
    print()
    print(f"Saved: {MODEL_PATH}")


if __name__ == "__main__":
    main()
