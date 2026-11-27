"""Backlog & Completion Journal persistence (journal.json)."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

VALID_STATUSES = ("Playing", "Completed", "Backlog", "Abandoned")


@dataclass
class JournalEntry:
    game_id: str
    game_name: str
    system: str
    status: str = "Playing"
    rating: int = 0  # 0 = unrated, 1-5 stars
    completion_date: str = ""
    note: str = ""
    updated_at: str = ""

    def to_dict(self) -> Dict[str, object]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, object]) -> "JournalEntry":
        status = str(data.get("status", "Playing"))
        if status not in VALID_STATUSES:
            status = "Playing"
        rating = max(0, min(5, int(data.get("rating", 0) or 0)))
        return cls(
            game_id=str(data.get("game_id", "")),
            game_name=str(data.get("game_name", "")),
            system=str(data.get("system", "RETRO")),
            status=status,
            rating=rating,
            completion_date=str(data.get("completion_date", "")),
            note=str(data.get("note", "")),
            updated_at=str(data.get("updated_at", "")),
        )


class JournalStore:
    def __init__(self, journal_file: Path, seed_dev_defaults: bool = False) -> None:
        self.journal_file = journal_file
        self._entries: Dict[str, JournalEntry] = {}
        self.load()
        if seed_dev_defaults and not self._entries:
            self._seed_demo_entries()

    def _seed_demo_entries(self) -> None:
        self.upsert(
            game_id="gba__pokemon_emerald_version",
            game_name="Pokemon - Emerald Version",
            system="GBA",
            status="Completed",
            rating=5,
            completion_date="2026-11-25",
            note="Beat the Elite Four! My Blaziken carried the team at lvl 52.",
        )
        self.upsert(
            game_id="portmaster__stardew_valley",
            game_name="Stardew Valley",
            system="PORTMASTER",
            status="Playing",
            rating=5,
            note="Year 2 Summer — finishing the Community Center bundles.",
        )
        self.upsert(
            game_id="snes__chrono_trigger",
            game_name="Chrono Trigger",
            system="SNES",
            status="Playing",
            rating=5,
            note="Just reached Zeal Kingdom. Soundtrack is timeless.",
        )
        self.upsert(
            game_id="portmaster__celeste",
            game_name="Celeste",
            system="PORTMASTER",
            status="Completed",
            rating=5,
            completion_date="2026-11-18",
            note="Summit cleared with 87 strawberries!",
        )
        self.upsert(
            game_id="snes__super_metroid",
            game_name="Super Metroid",
            system="SNES",
            status="Backlog",
            rating=0,
            note="Next up after Chrono Trigger.",
        )

    def load(self) -> None:
        self._entries.clear()
        if not self.journal_file.is_file():
            return
        try:
            raw = json.loads(self.journal_file.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for gid, rec in raw.items():
                    if isinstance(rec, dict):
                        entry = JournalEntry.from_dict({**rec, "game_id": gid})
                        self._entries[gid] = entry
        except (OSError, json.JSONDecodeError):
            pass

    def save(self) -> None:
        self.journal_file.parent.mkdir(parents=True, exist_ok=True)
        payload = {gid: entry.to_dict() for gid, entry in self._entries.items()}
        tmp = self.journal_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        tmp.replace(self.journal_file)

    def get(self, game_id: str) -> Optional[JournalEntry]:
        return self._entries.get(game_id)

    def list_all(self, status_filter: Optional[str] = None) -> List[JournalEntry]:
        entries = list(self._entries.values())
        if status_filter and status_filter in VALID_STATUSES:
            entries = [e for e in entries if e.status == status_filter]
        entries.sort(key=lambda e: e.updated_at or "", reverse=True)
        return entries

    def upsert(
        self,
        game_id: str,
        game_name: str,
        system: str,
        status: Optional[str] = None,
        rating: Optional[int] = None,
        completion_date: Optional[str] = None,
        note: Optional[str] = None,
    ) -> JournalEntry:
        existing = self._entries.get(game_id)
        now_iso = datetime.now().strftime("%Y-%m-%d %H:%M")

        new_status = status if status in VALID_STATUSES else (existing.status if existing else "Playing")
        new_rating = max(0, min(5, rating)) if rating is not None else (existing.rating if existing else 0)

        if completion_date is not None:
            new_comp_date = completion_date
        elif new_status == "Completed" and (not existing or not existing.completion_date):
            new_comp_date = datetime.now().strftime("%Y-%m-%d")
        else:
            new_comp_date = existing.completion_date if existing else ""

        new_note = note if note is not None else (existing.note if existing else "")

        entry = JournalEntry(
            game_id=game_id,
            game_name=game_name,
            system=system,
            status=new_status,
            rating=new_rating,
            completion_date=new_comp_date,
            note=new_note,
            updated_at=now_iso,
        )
        self._entries[game_id] = entry
        self.save()
        return entry

    def cycle_status(self, game_id: str, game_name: str, system: str) -> JournalEntry:
        current = self._entries.get(game_id)
        cur_status = current.status if current else "Backlog"
        idx = (VALID_STATUSES.index(cur_status) + 1) % len(VALID_STATUSES)
        return self.upsert(game_id=game_id, game_name=game_name, system=system, status=VALID_STATUSES[idx])

    def delete(self, game_id: str) -> bool:
        if game_id in self._entries:
            del self._entries[game_id]
            self.save()
            return True
        return False

    def status_counts(self) -> Dict[str, int]:
        counts = {s: 0 for s in VALID_STATUSES}
        for e in self._entries.values():
            counts[e.status] = counts.get(e.status, 0) + 1
        return counts

    def latest_entry(self) -> Optional[JournalEntry]:
        all_entries = self.list_all()
        for e in all_entries:
            if e.note:
                return e
        return all_entries[0] if all_entries else None
