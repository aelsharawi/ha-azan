"""Decide which prayer playback actions to take after a restart."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from .prayer_times import PRAYERS
from .schedule import DEFAULT_REMINDER_MINUTES, reminder_time


@dataclass(frozen=True)
class Action:
    """An ordered recovery action with optional prayer, source and delay."""

    kind: Literal["restore_volumes", "replay_azan", "play_dua", "play_reminder", "clear"]
    prayer: str | None = None
    dua: str | None = None
    delay_seconds: float = 0


def _timestamp(value: Any) -> float | None:
    try:
        parsed = datetime.fromisoformat(value)
        return parsed.timestamp() if parsed.tzinfo is not None else None
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def decide(
    state: dict[str, Any], now: datetime, times: dict[str, datetime],
    enabled: dict[str, bool], reminders: dict[str, bool], reminder_minutes: dict[str, int],
) -> list[Action]:
    """Restore volumes, recover at most one prayer sequence, and clear stale markers."""
    actions = [Action("restore_volumes")] if state.get("busy") else []
    current = now.timestamp()
    playing = state.get("playing") or {}
    if playing.get("kind") == "recitation":
        return [Action("restore_volumes"), Action("clear")]
    pending = state.get("pending_dua") or {}
    prayer = playing.get("prayer")
    started = _timestamp(playing.get("started"))

    if (
        playing.get("kind") in {"azan", "ramadan_dua"} and prayer in PRAYERS and prayer in times
        and enabled.get(prayer, False) and started is not None
        and 0 <= current - started <= 360 and 0 <= current - times[prayer].timestamp() <= 360
    ):
        dua = pending.get("dua") if pending.get("prayer") == prayer else None
        actions.append(Action("replay_azan", prayer, dua))
    else:
        due = _timestamp(pending.get("due"))
        prayer = pending.get("prayer")
        if (
            prayer in PRAYERS and enabled.get(prayer, False)
            and pending.get("dua") and due is not None
            and -600 <= due - current <= 300
        ):
            actions.append(Action("play_dua", prayer, pending["dua"], max(0, due - current)))
        else:
            missed = [
                (reminder_time(times[p], minutes).timestamp(), p)
                for p in PRAYERS
                if p in times and current < times[p].timestamp()
                and enabled.get(p, False) and reminders.get(p, False)
                and (minutes := reminder_minutes.get(p, DEFAULT_REMINDER_MINUTES)) > 0
                and 0 <= current - reminder_time(times[p], minutes).timestamp() <= 240
            ]
            if missed:
                actions.append(Action("play_reminder", max(missed)[1]))

    return [*actions, Action("clear")]
