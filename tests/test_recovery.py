"""Exercise recovery windows and the ordering of cleanup and playback."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

AZAN = datetime(2026, 12, 4, 10, 0, tzinfo=UTC)


def decide(recovery, state, now, enabled=True, reminder=True, minutes=15):
    return recovery.decide(
        state, now, {"dhuhr": AZAN}, {"dhuhr": enabled},
        {"dhuhr": reminder}, {"dhuhr": minutes},
    )


@pytest.mark.parametrize(
    ("age_minutes", "started_minutes", "enabled", "replay"),
    [(2, 0, True, True), (6, 0, True, True), (7, 0, True, False),
     (2, -5, True, False), (2, 0, False, False), (-1, -2, True, False)],
)
def test_interrupted_azan(recovery, age_minutes, started_minutes, enabled, replay):
    now = AZAN + timedelta(minutes=age_minutes)
    state = {
        "busy": True,
        "playing": {
            "kind": "azan", "prayer": "dhuhr",
            "started": (AZAN + timedelta(minutes=started_minutes)).isoformat(),
        },
    }
    expected = [recovery.Action("restore_volumes")]
    if replay:
        expected.append(recovery.Action("replay_azan", "dhuhr"))
    assert decide(recovery, state, now, enabled=enabled) == [*expected, recovery.Action("clear")]


@pytest.mark.parametrize(
    ("due_in", "expected_delay"), [(30, 30), (-30, 0), (-900, None), (301, None)],
)
def test_pending_dua_without_azan(recovery, due_in, expected_delay):
    now = AZAN + timedelta(minutes=4)
    state = {
        "playing": None, "pending_dua": {
            "prayer": "dhuhr", "dua": "dua.mp3",
            "due": (now + timedelta(seconds=due_in)).isoformat(),
        },
    }
    expected = []
    if expected_delay is not None:
        expected.append(recovery.Action("play_dua", "dhuhr", "dua.mp3", expected_delay))
    assert decide(recovery, state, now) == [*expected, recovery.Action("clear")]


def test_replay_includes_following_dua(recovery):
    state = {
        "playing": {"kind": "azan", "prayer": "dhuhr", "started": AZAN.isoformat()},
        "pending_dua": {"prayer": "dhuhr", "dua": "dua.mp3", "due": AZAN.isoformat()},
    }
    assert decide(recovery, state, AZAN + timedelta(minutes=2)) == [
        recovery.Action("replay_azan", "dhuhr", "dua.mp3"), recovery.Action("clear"),
    ]


@pytest.mark.parametrize(("age", "replay"), [(6, True), (7, False)])
def test_interrupted_ramadan_dua(recovery, age, replay):
    state = {
        "busy": True,
        "playing": {"kind": "ramadan_dua", "prayer": "maghrib", "started": AZAN.isoformat()},
    }
    expected = [recovery.Action("restore_volumes")]
    if replay:
        expected.append(recovery.Action("replay_azan", "maghrib"))
    assert recovery.decide(
        state, AZAN + timedelta(minutes=age), {"maghrib": AZAN}, {"maghrib": True}, {}, {},
    ) == [*expected, recovery.Action("clear")]


@pytest.mark.parametrize(
    ("enabled", "reminder", "minutes", "replay"),
    [(True, True, 15, True), (True, False, 15, False),
     (False, True, 15, False), (True, True, 0, False), (True, True, 17, False)],
)
def test_reminder_missed_three_minutes_ago(recovery, enabled, reminder, minutes, replay):
    expected = [recovery.Action("play_reminder", "dhuhr")] if replay else []
    now = AZAN - timedelta(minutes=12)
    assert decide(recovery, {}, now, enabled, reminder, minutes) == [
        *expected, recovery.Action("clear"),
    ]


def test_interrupted_recitation_only_restores_volumes(recovery):
    now = AZAN - timedelta(minutes=12)
    state = {
        "busy": True,
        "playing": {"kind": "recitation", "recitation_id": "kahf", "started": now.isoformat()},
        "pending_dua": {"prayer": "dhuhr", "dua": "dua.mp3", "due": now.isoformat()},
    }
    assert decide(recovery, state, now) == [
        recovery.Action("restore_volumes"), recovery.Action("clear"),
    ]


@pytest.mark.parametrize("seconds", [0, 30, 120])
def test_never_recover_a_reminder_at_or_after_prayer(recovery, seconds):
    now = AZAN + timedelta(seconds=seconds)
    assert decide(recovery, {}, now, minutes=2) == [recovery.Action("clear")]


@pytest.mark.parametrize("interrupted", [False, True])
def test_disabled_prayer_does_not_resume_pending_dua(recovery, interrupted):
    state = {
        "busy": True,
        "pending_dua": {"prayer": "dhuhr", "dua": "dua.mp3", "due": AZAN.isoformat()},
    }
    if interrupted:
        state["playing"] = {"kind": "azan", "prayer": "dhuhr", "started": AZAN.isoformat()}
    assert decide(recovery, state, AZAN, enabled=False) == [
        recovery.Action("restore_volumes"), recovery.Action("clear"),
    ]
