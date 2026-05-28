"""Mission engine — gamification (XP, streak, level) + load/save state.

Pattern: trade_crypto/research/missions.py (simplified for polymarket).
"""

import json
from datetime import date, datetime, timedelta
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent.parent
MISSIONS_JSON = BASE_DIR / "research" / "missions.json"
MISSIONS_DIR = BASE_DIR / "missions"


LEVELS = [
    (0,    "Apprentice"),
    (150,  "Researcher"),
    (400,  "Scientist"),
    (800,  "Professor"),
    (1500, "Grand Master"),
]

XP_BY_DIFFICULTY = {"easy": 30, "medium": 60, "hard": 100}


def get_level(total_xp: int) -> tuple[int, str]:
    """Return (level_num, level_name) for given total XP."""
    lvl, name = 1, LEVELS[0][1]
    for i, (threshold, n) in enumerate(LEVELS, start=1):
        if total_xp >= threshold:
            lvl, name = i, n
    return lvl, name


def _default_state() -> dict:
    return {
        "meta": {
            "total_xp": 0,
            "level": 1,
            "level_name": "Apprentice",
            "current_streak": 0,
            "longest_streak": 0,
            "last_mission_date": None,
            "mission_count": 0,
        },
        "missions": [],
    }


class MissionEngine:
    """Load, mutate, and save the mission ledger."""

    def __init__(self, path: Path = MISSIONS_JSON):
        self.path = Path(path)
        self._data = self._load()

    def _load(self) -> dict:
        if not self.path.exists():
            return _default_state()
        try:
            with self.path.open(encoding="utf-8") as f:
                data = json.load(f)
            # backfill missing keys
            default = _default_state()
            for k, v in default.items():
                data.setdefault(k, v)
            for k, v in default["meta"].items():
                data["meta"].setdefault(k, v)
            return data
        except (json.JSONDecodeError, OSError):
            return _default_state()

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("w", encoding="utf-8") as f:
            json.dump(self._data, f, ensure_ascii=False, indent=2)

    # ------------------------------------------------------------------
    # Mission CRUD
    # ------------------------------------------------------------------

    def add_mission(self, mission: dict):
        """Append mission + recompute meta (XP, streak, level)."""
        mission.setdefault("xp_reward", XP_BY_DIFFICULTY.get(mission.get("difficulty", "medium"), 60))
        mission.setdefault("status", "completed")
        mission.setdefault("date", datetime.now().strftime("%Y-%m-%d"))

        self._data["missions"].append(mission)
        meta = self._data["meta"]
        meta["mission_count"] = len(self._data["missions"])

        if mission["status"] == "completed":
            meta["total_xp"] += int(mission.get("xp_reward", 0))
            self._update_streak(mission["date"])

        lvl, name = get_level(meta["total_xp"])
        meta["level"] = lvl
        meta["level_name"] = name

    def _update_streak(self, mission_date_str: str):
        meta = self._data["meta"]
        try:
            today = date.fromisoformat(mission_date_str)
        except ValueError:
            return

        last_str = meta.get("last_mission_date")
        if last_str:
            try:
                last = date.fromisoformat(last_str)
            except ValueError:
                last = None
        else:
            last = None

        if last is None:
            meta["current_streak"] = 1
        elif today == last:
            # same day, multiple missions — don't double-count streak
            pass
        elif today - last == timedelta(days=1):
            meta["current_streak"] += 1
        else:
            # gap > 1 day — reset
            meta["current_streak"] = 1

        meta["longest_streak"] = max(meta["longest_streak"], meta["current_streak"])
        meta["last_mission_date"] = mission_date_str

    @property
    def data(self) -> dict:
        return self._data

    @property
    def missions(self) -> list[dict]:
        return self._data["missions"]

    @property
    def meta(self) -> dict:
        return self._data["meta"]

    def next_mission_id(self) -> str:
        """Return next mission_id like 'mission_006'."""
        n = len(self._data["missions"]) + 1
        return f"mission_{n:03d}"


# ---------------------------------------------------------------------------
# Helpers used by dashboard API
# ---------------------------------------------------------------------------

def load_state() -> dict:
    return MissionEngine().data


def list_mission_files() -> list[dict]:
    """Return list of {mission_id, md_path, json_path} for files in missions/."""
    out = []
    if not MISSIONS_DIR.exists():
        return out
    for md in sorted(MISSIONS_DIR.glob("mission_*.md")):
        stem = md.stem
        json_file = MISSIONS_DIR / f"{stem}.json"
        out.append({
            "mission_id": stem,
            "md_path": str(md),
            "json_path": str(json_file) if json_file.exists() else None,
        })
    return out


def read_mission_md(mission_id: str) -> str | None:
    """Return raw markdown content for a mission, or None if missing."""
    if not mission_id.startswith("mission_"):
        return None
    md_path = MISSIONS_DIR / f"{mission_id}.md"
    if not md_path.exists():
        # try glob — instruction allows mission_NNN_name.md
        matches = list(MISSIONS_DIR.glob(f"{mission_id}*.md"))
        if not matches:
            return None
        md_path = matches[0]
    return md_path.read_text(encoding="utf-8")
