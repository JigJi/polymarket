"""Level 2 — Meta-learner: empirical WR table by cell.

Computes conditional win-rate across nested aggregation levels:

  Level A:  strategy
  Level B:  strategy × edge_band
  Level C:  strategy × edge_band × horizon_band
  Level D:  strategy × edge_band × horizon_band × category

`lookup_cell()` walks D→C→B→A and returns the most-specific cell with
n >= MIN_CELL_N. Cells with fewer samples are "insufficient" and pass
through the filter (we're still learning).

Used by Filter 8 in `signal_core.evaluate_signal` to reject signals whose
proven WR is below a threshold (e.g. <55%) AT the most specific reliable
level we have data for.

Re-fit on demand (`python -m research.meta_learner`) or nightly.
"""

import json
import os
import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field

DB_PATH = os.path.join(os.path.dirname(__file__), "..", "data", "polymarket.db")
MODEL_PATH = os.path.join(os.path.dirname(__file__), "meta_learner_model.json")

MIN_CELL_N = 20   # require >=20 samples per cell before we trust its WR

EDGE_BANDS = [
    (-1.0, -0.01, "neg"),
    (-0.01, 0.01, "near0"),
    (0.01, 0.03, "1to3"),
    (0.03, 0.05, "3to5"),
    (0.05, 0.10, "5to10"),
    (0.10, 0.20, "10to20"),
    (0.20, 2.0, "20plus"),
]

HORIZON_BANDS = [
    (0, 7, "0to7d"),
    (7, 30, "8to30d"),
    (30, 90, "31to90d"),
    (90, 180, "91to180d"),
    (180, 9999, "180dplus"),
]


def _edge_band(edge: float | None) -> str:
    if edge is None:
        return "unknown"
    for lo, hi, label in EDGE_BANDS:
        if lo <= edge < hi:
            return label
    return "unknown"


def _horizon_band(days: float | None) -> str:
    if days is None:
        return "unknown"
    for lo, hi, label in HORIZON_BANDS:
        if lo <= days < hi:
            return label
    return "unknown"


@dataclass
class Cell:
    n: int = 0
    wins: int = 0

    @property
    def wr(self) -> float | None:
        return (self.wins / self.n) if self.n else None

    def to_dict(self) -> dict:
        return {"n": self.n, "wins": self.wins, "wr": self.wr}


def _settled_rows(conn: sqlite3.Connection) -> list[dict]:
    """Pull settled trades joined with market end_date to derive horizon-at-entry.

    horizon_days = days between entry_ts and market.end_date (NOT now — we need
    horizon as it was when the bet was placed).
    """
    rows = conn.execute("""
        SELECT t.strategy, t.edge_at_entry, t.status, t.entry_ts,
               m.category, m.end_date
        FROM trades t LEFT JOIN markets m ON m.id = t.market_id
        WHERE t.status IN ('won','lost') AND t.edge_at_entry IS NOT NULL
    """).fetchall()

    out = []
    for r in rows:
        strategy = r[0]
        edge = r[1]
        won = 1 if r[2] == "won" else 0
        entry_ts = r[3]
        category = r[4] or "other"
        end_date = r[5]
        days = None
        if entry_ts and end_date:
            try:
                from datetime import datetime, timezone
                e_dt = datetime.fromisoformat(entry_ts)
                if e_dt.tzinfo is None:
                    e_dt = e_dt.replace(tzinfo=timezone.utc)
                ed_dt = datetime.fromisoformat(end_date)
                if ed_dt.tzinfo is None:
                    ed_dt = ed_dt.replace(tzinfo=timezone.utc)
                days = (ed_dt - e_dt).total_seconds() / 86400
            except (ValueError, TypeError):
                pass
        out.append({
            "strategy": strategy,
            "edge_band": _edge_band(edge),
            "horizon_band": _horizon_band(days),
            "category": category,
            "won": won,
        })
    return out


@dataclass
class MetaFit:
    n: int
    fit_ts: str
    level_a: dict = field(default_factory=dict)   # strategy -> Cell
    level_b: dict = field(default_factory=dict)   # (strategy, edge_band) -> Cell
    level_c: dict = field(default_factory=dict)   # (strategy, edge_band, horizon_band) -> Cell
    level_d: dict = field(default_factory=dict)   # (strategy, edge_band, horizon_band, category) -> Cell

    def to_dict(self) -> dict:
        # JSON keys must be strings — encode tuples as "|" separated
        def _enc(d):
            out = {}
            for k, c in d.items():
                key = k if isinstance(k, str) else "|".join(str(x) for x in k)
                out[key] = c.to_dict()
            return out
        return {
            "n": self.n,
            "fit_ts": self.fit_ts,
            "min_cell_n": MIN_CELL_N,
            "level_a": _enc(self.level_a),
            "level_b": _enc(self.level_b),
            "level_c": _enc(self.level_c),
            "level_d": _enc(self.level_d),
        }


def fit(conn: sqlite3.Connection) -> MetaFit:
    from datetime import datetime, timezone, timedelta
    TZ_BKK = timezone(timedelta(hours=7))

    rows = _settled_rows(conn)

    a = defaultdict(Cell)
    b = defaultdict(Cell)
    c = defaultdict(Cell)
    d = defaultdict(Cell)

    for r in rows:
        s, eb, hb, cat, w = r["strategy"], r["edge_band"], r["horizon_band"], r["category"], r["won"]
        for cell, key in [(a, s),
                          (b, (s, eb)),
                          (c, (s, eb, hb)),
                          (d, (s, eb, hb, cat))]:
            cell[key].n += 1
            cell[key].wins += w

    return MetaFit(
        n=len(rows),
        fit_ts=datetime.now(TZ_BKK).isoformat(timespec="seconds"),
        level_a=dict(a),
        level_b=dict(b),
        level_c=dict(c),
        level_d=dict(d),
    )


def save(fit_obj: MetaFit, path: str = MODEL_PATH) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(fit_obj.to_dict(), f, indent=2)


def load(path: str = MODEL_PATH) -> dict | None:
    if not os.path.exists(path):
        return None
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def lookup_cell(strategy: str, category: str, edge: float, horizon_days: float | None,
                model: dict | None = None) -> dict:
    """Walk D→C→B→A. Return most-specific cell with n>=MIN_CELL_N.

    Returns {"level": "A"/"B"/"C"/"D"/"none", "n": int, "wr": float|None,
             "trusted": bool}.
    If no level has enough samples, level="none", trusted=False — Filter 8
    should let the signal through (we're still in learning phase).
    """
    if model is None:
        model = load()
    if model is None:
        return {"level": "none", "n": 0, "wr": None, "trusted": False}

    eb = _edge_band(edge)
    hb = _horizon_band(horizon_days)
    cat = category or "other"
    threshold = model.get("min_cell_n", MIN_CELL_N)

    candidates = [
        ("D", "|".join([strategy, eb, hb, cat]),     model.get("level_d", {})),
        ("C", "|".join([strategy, eb, hb]),          model.get("level_c", {})),
        ("B", "|".join([strategy, eb]),              model.get("level_b", {})),
        ("A", strategy,                              model.get("level_a", {})),
    ]
    for level, key, table in candidates:
        cell = table.get(key)
        if cell and cell["n"] >= threshold:
            return {"level": level, "n": cell["n"], "wr": cell["wr"], "trusted": True}

    # Nothing trusted — return whatever the most-specific non-empty cell shows
    for level, key, table in candidates:
        cell = table.get(key)
        if cell and cell["n"] > 0:
            return {"level": level, "n": cell["n"], "wr": cell["wr"], "trusted": False}

    return {"level": "none", "n": 0, "wr": None, "trusted": False}


def main():
    conn = sqlite3.connect(DB_PATH)
    fit_obj = fit(conn)
    conn.close()
    save(fit_obj)

    print(f"Meta-learner fit — n={fit_obj.n} (cell threshold: {MIN_CELL_N})")
    print()
    print("=== Level A (strategy only) ===")
    print(f"  {'strategy':>20}  {'n':>4}  {'wins':>4}  {'WR':>6}  {'trust':>6}")
    for strat, cell in sorted(fit_obj.level_a.items(), key=lambda x: -x[1].n):
        trust = "YES" if cell.n >= MIN_CELL_N else "no"
        wr = f"{cell.wr*100:.1f}%" if cell.wr is not None else "--"
        print(f"  {strat:>20}  {cell.n:>4}  {cell.wins:>4}  {wr:>6}  {trust:>6}")

    print()
    print("=== Level B (strategy × edge_band) — trusted cells only ===")
    trusted_b = {k: c for k, c in fit_obj.level_b.items() if c.n >= MIN_CELL_N}
    if not trusted_b:
        print(f"  (none yet — need {MIN_CELL_N}+ trades per cell)")
    else:
        print(f"  {'strategy':>20}  {'edge':>8}  {'n':>4}  {'WR':>6}")
        for (strat, eb), cell in sorted(trusted_b.items(), key=lambda x: -x[1].n):
            wr = f"{cell.wr*100:.1f}%" if cell.wr is not None else "--"
            print(f"  {strat:>20}  {eb:>8}  {cell.n:>4}  {wr:>6}")

    print()
    print(f"Saved: {MODEL_PATH}")


if __name__ == "__main__":
    main()
