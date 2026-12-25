"""Odznaky pro žáka: za pravidelnost, zlepšení a čisté zahrání. Počítají se z nahrávek a hodin.

Jednou získaný stupeň zůstává (tabulka badge), i když učitel nahrávku smaže nebo zpřísní hodnocení.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Prague")
COMPLETE = 0.9  # jako „celá skladba“ se bere aspoň tolik taktů

# klíč: (název, co se počítá, stupně)
BADGES: dict[str, tuple[str, str, tuple[int, ...]]] = {
    "streak": ("Dny v řadě", "Nejdelší řada dní s nahrávkou", (3, 7, 14, 30)),
    "goals": ("Splněno na hodinu", "Hodiny, na které máš zahráno všechno", (1, 5, 10, 20)),
    "improved": ("Lepší a lepší", "Skladby, kde máš aspoň o půlku míň chyb než napoprvé", (1, 3, 5, 10)),
    "clean": ("Bez chybičky", "Skladby zahrané celé bez taktu k opravě", (1, 3, 5, 10)),
    "plays": ("Pilné ruce", "Kolikrát sis zahrál", (10, 50, 100, 250)),
    "loyal": ("Nevzdám to", "Nejvíc zahrání jedné skladby", (5, 10, 25, 50)),
    "pieces": ("Repertoár", "Různé skladby", (3, 10, 20, 40)),
    "minutes": ("Nahraný čas", "Minuty na nahrávkách", (30, 120, 300, 600)),
}


def longest_streak(days: set[date]) -> int:
    best = 0
    for d in days:
        if d - timedelta(days=1) in days:
            continue
        n = 1
        while d + timedelta(days=n) in days:
            n += 1
        best = max(best, n)
    return best


def current_streak(days: set[date], today: date) -> int:
    """Řada, která ještě běží: poslední den je dnes nebo včera."""
    d = today if today in days else today - timedelta(days=1)
    n = 0
    while d - timedelta(days=n) in days:
        n += 1
    return n


def counts(plays: list[dict], lessons: list[dict], today: date | None = None) -> tuple[dict[str, int], int]:
    """Hodnoty pro odznaky a běžící řada dní. `plays` = vyhodnocené nahrávky žáka, kde sedí noty."""
    today = today or datetime.now(TZ).date()
    days = {datetime.fromisoformat(p["created_at"]).astimezone(TZ).date() for p in plays}
    by: dict[str, list[dict]] = defaultdict(list)
    for p in sorted(plays, key=lambda p: p["created_at"]):
        by[p["title"]].append(p)
    improved = clean = 0
    for ps in by.values():
        whole = [p["measures_to_fix"] for p in ps if p["measures_played"] and p["measures_played"] >= COMPLETE * p["measures_total"]]
        clean += 0 in whole
        # z jedné chyby na nulu ještě není velké zlepšení, může to být náhoda
        improved += len(whole) >= 2 and whole[0] >= 2 and min(whole[1:]) <= whole[0] / 2
    done = 0
    for le in lessons:
        goals = [t for t in le["review"] if t["goal"]]
        done += bool(goals) and all(t["played"] >= t["goal"] for t in goals)
    return {
        "streak": longest_streak(days),
        "goals": done,
        "improved": improved,
        "clean": clean,
        "plays": len(plays),
        "loyal": max((len(ps) for ps in by.values()), default=0),
        "pieces": len(by),
        "minutes": int(sum(p["duration_s"] or 0 for p in plays) // 60),
    }, current_streak(days, today)


def overview(values: dict[str, int], earned: dict[str, int]) -> list[dict]:
    out = []
    for key, (name, what, steps) in BADGES.items():
        level = max(earned.get(key, 0), sum(values[key] >= s for s in steps))
        out.append({"key": key, "name": name, "what": what, "level": level, "levels": len(steps), "value": values[key], "next": steps[level] if level < len(steps) else None})
    return out
