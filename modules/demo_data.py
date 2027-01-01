"""Fictional demonstration data. Every person, unit and record here is made up.

The demo thresholds are examples for demonstrating the indicators. They are not
official rules, and an authorized Administrator should replace them for real use.
"""
from __future__ import annotations

import random
from datetime import date, datetime, timedelta

from authentication.permissions import Permission
from core import validation
from core.errors import ValidationError
from modules.base import Service, now_stored
from modules.settings import SettingsService
from modules.wellbeing import SOURCE_GOOGLE, SOURCE_PAPER

DEMO_UNITS = ("Alpha Unit", "Bravo Unit", "Charlie Unit")
DEMO_RANKS = ("Constable", "Head Constable", "Assistant Sub-Inspector", "Sub-Inspector")
DEMO_AREAS = ["Area A", "Area B", "Area C"]
DEMO_PERSONNEL_COUNT = 12
DEMO_WEEKS = 8
DEMO_THRESHOLDS = {"long_duty_threshold_hours": 12, "min_rest_threshold_hours": 8}


def demo_personnel() -> list[dict]:
    return [{
        "code": f"P-{1001 + index}",
        "name": f"Demo Person {index + 1:02d}",
        "rank": DEMO_RANKS[index % len(DEMO_RANKS)],
        "unit": DEMO_UNITS[index % len(DEMO_UNITS)],
    } for index in range(DEMO_PERSONNEL_COUNT)]


class DemoDataService(Service):
    def __init__(self, db, audit, settings: SettingsService):
        super().__init__(db, audit)
        self.settings = settings

    def can_load(self) -> bool:
        return not self.db.scalar("SELECT COUNT(*) FROM personnel")

    def load(self, session, seed: int = 2026, today: date | None = None) -> dict:
        """Fill an empty database with fictional personnel, duties and responses."""
        self._require(session, Permission.SETTINGS_MANAGE)
        if not self.can_load():
            raise ValidationError("Demo data can only be loaded into an empty database.")
        rng = random.Random(seed)
        current = today or date.today()
        counts = {"personnel": 0, "duty_records": 0, "schedules": 0, "responses": 0}

        with self.db.transaction():
            people = []
            for person in demo_personnel():
                now = now_stored()
                cursor = self.db.execute(
                    "INSERT INTO personnel (personnel_code, display_name, rank, unit, created_by, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (person["code"], person["name"], person["rank"], person["unit"], session.user_id, now, now),
                )
                people.append(cursor.lastrowid)
                counts["personnel"] += 1

            for index, person_id in enumerate(people):
                # A few people get a heavier pattern so that the indicators have something to show.
                heavy = index in (1, 5, 9)
                self._add_duties(session, rng, person_id, current, heavy, counts)
                self._add_responses(session, rng, person_id, current, heavy, counts)

            self.settings.update(session, {
                "approved_duty_areas": DEMO_AREAS,
                **{key: value for key, value in DEMO_THRESHOLDS.items() if self.settings.get(key) is None},
            })
            self.audit.record(session, "DEMO_DATA_LOADED", "system", "",
                              details=", ".join(f"{key}: {value}" for key, value in counts.items()))
        return counts

    def _add_duties(self, session, rng, person_id, today, heavy, counts) -> None:
        day = today - timedelta(weeks=DEMO_WEEKS)
        cursor_time = datetime(day.year, day.month, day.day, 6, 0)
        end_of_history = datetime(today.year, today.month, today.day, 0, 0)
        while True:
            start = cursor_time + timedelta(minutes=rng.choice((0, 0, 15, 30)))
            hours = rng.choice((12, 13, 14, 10) if heavy else (8, 8, 9, 10))
            end = start + timedelta(hours=hours, minutes=rng.choice((0, 0, 15, 30)))
            if end >= end_of_history:
                break
            duty_type = rng.choice(("General Duty", "Guard Duty", "Night Duty", "Training"))
            area = rng.choice(DEMO_AREAS)
            planned_start = start.replace(minute=0)
            planned_end = planned_start + timedelta(hours=hours)
            stamp = now_stored()
            schedule = self.db.execute(
                "INSERT INTO duty_schedules (personnel_id, duty_type, start_at, end_at, duty_area, status, created_by, "
                "updated_by, created_at, updated_at) VALUES (?, ?, ?, ?, ?, 'Completed', ?, ?, ?, ?)",
                (person_id, duty_type, validation.to_stored(planned_start), validation.to_stored(planned_end), area,
                 session.user_id, session.user_id, stamp, stamp),
            )
            self.db.execute(
                "INSERT INTO duty_records (personnel_id, schedule_id, duty_type, start_at, end_at, duty_area, created_by, "
                "updated_by, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (person_id, schedule.lastrowid, duty_type, validation.to_stored(start), validation.to_stored(end), area,
                 session.user_id, session.user_id, stamp, stamp),
            )
            counts["schedules"] += 1
            counts["duty_records"] += 1
            rest = rng.choice((6, 7, 9, 10, 12)) if heavy else rng.choice((14, 16, 24, 30, 48))
            cursor_time = end + timedelta(hours=rest)

        # A few planned duties ahead, not yet carried out.
        upcoming = datetime(today.year, today.month, today.day, 6, 0) + timedelta(days=1)
        for _ in range(3):
            stamp = now_stored()
            self.db.execute(
                "INSERT INTO duty_schedules (personnel_id, duty_type, start_at, end_at, duty_area, created_by, updated_by, "
                "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (person_id, rng.choice(("General Duty", "Guard Duty")), validation.to_stored(upcoming),
                 validation.to_stored(upcoming + timedelta(hours=8)), rng.choice(DEMO_AREAS),
                 session.user_id, session.user_id, stamp, stamp),
            )
            counts["schedules"] += 1
            upcoming += timedelta(days=2)

    def _add_responses(self, session, rng, person_id, today, heavy, counts) -> None:
        def score(base: float) -> int:
            return max(1, min(5, round(base + rng.uniform(-0.8, 0.8))))

        total_days = DEMO_WEEKS * 7
        for offset in range(total_days, 0, -1):
            if rng.random() > 0.35:
                continue
            day = today - timedelta(days=offset)
            when = datetime(day.year, day.month, day.day, rng.randint(17, 21), rng.randint(0, 59),
                            rng.randint(0, 59) if rng.random() < 0.6 else 0)
            # Later dates drift a little in the heavy group, so that trends can be seen.
            drift = (total_days - offset) / total_days if heavy else 0
            ratings = (
                score(3.9 - 1.5 * drift if heavy else 4.0),
                score(3.0 + 1.5 * drift if heavy else 2.0),
                score(2.8 + 1.4 * drift if heavy else 2.0),
                score(3.6 - 1.3 * drift if heavy else 3.9),
                score(3.6 - 1.2 * drift if heavy else 4.0),
            )
            online = when.second != 0
            stamp = now_stored()
            self.db.execute(
                "INSERT INTO wellbeing_responses (personnel_id, submitted_at, source, sleep, fatigue, stress, energy, "
                "wellbeing, entered_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (person_id, validation.to_stored(when), SOURCE_GOOGLE if online else SOURCE_PAPER, *ratings,
                 session.user_id, stamp),
            )
            counts["responses"] += 1
