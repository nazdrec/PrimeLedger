"""Goals: "I want this many full copies of a set" -- data/goals.json.

A goal is the user's own note of what they mean to buy: the set and how many complete copies of
it they want to end up with.  What is still to be bought follows from the inventory and is counted
anew every time; nothing but the set, the number and an optional remark is stored.  Once the
inventory holds that many copies the goal has done its job and is taken off (settle).

The app never touches the game: a goal is something the user typed, and the purchases are theirs.
"""
from __future__ import annotations

import json
import os
import threading
from datetime import datetime
from typing import Any, Dict, List

from . import analysis, config, demo
from .i18n import tr
from .wfm import valid_slug

GOALS_FILE = config.DATA_DIR / "goals.json"
VERSION = 1
MAX_TARGET = 99
MAX_NOTE = 200

_lock = threading.RLock()


def _clean(raw: Any) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for slug, goal in raw.items() if isinstance(raw, dict) else []:
        if not valid_slug(str(slug)) or not isinstance(goal, dict):
            continue
        target = goal.get("target")
        if isinstance(target, bool) or not isinstance(target, int) or not 1 <= target <= MAX_TARGET:
            continue
        out[str(slug)] = {"target": target, "note": " ".join(str(goal.get("note") or "").split())[:MAX_NOTE],
                          "created_at": goal.get("created_at") if isinstance(goal.get("created_at"), str) else None}
    return out


def load() -> Dict[str, Any]:
    """{"version", "goals": {set slug: {"target", "note", "created_at"}}}"""
    if demo.on():
        return {"version": VERSION, "goals": {slug: {"target": n, "note": "", "created_at": demo.since()}
                                              for slug, n in demo.GOALS.items()}}
    try:
        data = json.loads(GOALS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"version": VERSION, "goals": {}}
    return {"version": VERSION, "goals": _clean(data.get("goals") if isinstance(data, dict) else None)}


def _write(found: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    data = {"version": VERSION, "goals": _clean(found)}
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = GOALS_FILE.with_name(GOALS_FILE.name + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, GOALS_FILE)
    return data


def _not_the_example() -> None:
    if demo.on():
        raise ValueError(tr("Сейчас показан пример инвентаря. Уберите пример, чтобы вносить изменения."))


def set_goal(slug: str, target: Any, note: Any, catalog: Dict[str, Any], items: Dict[str, int]) -> Dict[str, Any]:
    """Write down that the user wants `target` full copies of the set (or change what was written)."""
    _not_the_example()
    st = catalog["sets"].get(slug) if catalog else None
    if not st:
        raise ValueError(tr("Такого комплекта нет в справочнике"))
    try:
        target = int(target)
    except (TypeError, ValueError):
        raise ValueError(tr("Число комплектов должно быть от 1 до 99")) from None
    if not 1 <= target <= MAX_TARGET:
        raise ValueError(tr("Число комплектов должно быть от 1 до 99"))
    have = analysis.set_progress(st, items)["complete"]
    if target <= have:
        raise ValueError(tr("Столько комплектов у вас уже собрано: {0}. Цель должна быть больше.", have))
    with _lock:
        found = load()["goals"]
        old = found.get(slug) or {}
        found[slug] = {"target": target, "note": str(note or ""),
                       "created_at": old.get("created_at") or datetime.now().astimezone().isoformat(timespec="seconds")}
        return _write(found)


def remove(slug: str) -> Dict[str, Any]:
    _not_the_example()
    with _lock:
        found = load()["goals"]
        found.pop(slug, None)
        return _write(found)


def settle(catalog: Dict[str, Any], items: Dict[str, int]) -> List[Dict[str, Any]]:
    """Take off the goals the inventory has reached and say which they were.

    A reached goal is not kept: after the sets are sold it would start asking for the same parts
    again.  A goal for a set the catalogue no longer has is left alone -- it may come back.
    """
    if demo.on() or not catalog:
        return []
    with _lock:
        found = load()["goals"]
        reached = []
        for slug, goal in list(found.items()):
            st = catalog["sets"].get(slug)
            if st and analysis.set_progress(st, items)["complete"] >= goal["target"]:
                reached.append({"slug": slug, "title": st["title"], "target": goal["target"]})
                del found[slug]
        if reached:
            _write(found)
        return reached
