"""Sleep blockers: a sleep may not overlap another sleep or anything that needs the baby awake."""
from datetime import UTC, datetime, timedelta

import pytest

from babytracker_client.sleep_rules import check, AWAKE_TYPES
from helpers import COMMON, AVA

M = 60
NOW = 1_000_000


def point(kind, object_type, minutes_ago, object_id=None):
    t = NOW - minutes_ago * M
    return {"object_type": object_type, "object_id": object_id or f"{object_type}@{minutes_ago}", "kind": kind, "start": t, "end": t}


def sleep(start_ago, end_ago=None, object_id=None):
    return {"object_type": "Sleep", "object_id": object_id or f"S@{start_ago}", "kind": "sleep",
            "start": NOW - start_ago * M, "end": None if end_ago is None else NOW - end_ago * M}


def ago(minutes):
    return NOW - minutes * M


# ---- start: a sleep left running from T

def test_start_with_nothing_after_is_fine():
    timeline = [point("wet diaper", "Diaper", 90), sleep(200, 120)]
    assert check(timeline, "start", NOW, start=ago(30)) == {"ok": True, "conflicts": [], "suggest": None, "reason": "ok"}


def test_the_bug_of_2026_12_20_start_behind_later_diapers_and_closed_naps():
    # started "30 min ago" while two diapers and three finished naps were already logged after that
    timeline = [point("wet diaper", "Diaper", 11), sleep(7, 6, "S1"), point("wet diaper", "Diaper", 6, "D2"),
                sleep(5.5, 5, "S2"), sleep(3, 2, "S3")]
    result = check(timeline, "start", NOW, start=ago(30))
    assert result["ok"] is False and result["reason"] == "awake_after"
    assert [c["object_id"] for c in result["conflicts"]] == ["Diaper@11", "S1", "D2", "S2", "S3"]
    # the nap that really happened ends at the first diaper
    assert result["suggest"] == {"action": "add", "start": ago(30), "end": ago(11)}


@pytest.mark.parametrize("object_type", sorted(AWAKE_TYPES))
def test_every_awake_kind_blocks_a_start_before_it(object_type):
    result = check([point("x", object_type, 10)], "start", NOW, start=ago(20))
    assert not result["ok"] and result["suggest"] == {"action": "add", "start": ago(20), "end": ago(10)}


@pytest.mark.parametrize("object_type", ["Joy", "Journal", "Milestone", "OtherActivity"])
def test_notes_milestones_and_other_activities_do_not_block(object_type):
    assert check([point("x", object_type, 10)], "start", NOW, start=ago(20))["ok"]


def test_a_start_inside_a_finished_nap_has_no_simple_fix():
    result = check([sleep(60, 20)], "start", NOW, start=ago(40))
    assert not result["ok"] and result["reason"] == "inside_sleep" and result["suggest"] is None


def test_a_start_before_a_later_nap_suggests_ending_where_that_nap_starts():
    result = check([sleep(30, 10)], "start", NOW, start=ago(60))
    assert result["reason"] == "overlaps_sleep" and result["suggest"] == {"action": "add", "start": ago(60), "end": ago(30)}


def test_a_running_sleep_blocks_a_new_start_after_its_start():
    result = check([sleep(30)], "start", NOW, start=ago(10))
    assert result["reason"] == "inside_sleep"


def test_a_start_just_after_the_last_nap_ended_is_fine():
    assert check([sleep(60, 30)], "start", NOW, start=ago(30))["ok"]


def test_nursing_spans_its_minutes():
    nursing = {"object_type": "Nursing", "object_id": "N", "kind": "nursing", "start": ago(40), "end": ago(25)}
    assert not check([nursing], "start", NOW, start=ago(30))["ok"]  # starting while still nursing
    assert check([nursing], "start", NOW, start=ago(25))["ok"]


def test_too_short_a_nap_is_not_suggested():
    result = check([point("wet diaper", "Diaper", 10)], "start", NOW, start=ago(10.5))
    assert not result["ok"] and result["suggest"] is None


def test_a_sleep_left_open_by_mistake_blocks_nothing():
    orphan = {**sleep(30, 30, "ORPHAN"), "unended": True}
    result = check([orphan, point("wet diaper", "Diaper", 10)], "start", NOW, start=ago(30))
    assert result["conflicts"] == [{**point("wet diaper", "Diaper", 10)}] and result["suggest"]["end"] == ago(10)


# ---- stop: the running sleep ends at E

def test_stop_with_nothing_in_between_is_fine():
    running = sleep(60)
    assert check([point("wet diaper", "Diaper", 70), running], "stop", NOW, end=ago(0), running=running)["ok"]


def test_stop_after_a_diaper_during_the_sleep_suggests_waking_at_the_diaper():
    running = sleep(60)
    result = check([running, point("wet diaper", "Diaper", 20)], "stop", NOW, end=ago(0), running=running)
    assert result["reason"] == "awake_during" and result["suggest"] == {"action": "stop", "start": ago(60), "end": ago(20)}


def test_stop_before_the_sleep_started_is_refused():
    running = sleep(30)
    assert check([running], "stop", NOW, end=ago(40), running=running)["reason"] == "before_start"


def test_stop_without_a_running_sleep_is_refused():
    assert check([], "stop", NOW, end=ago(0))["reason"] == "not_running"


# ---- add: a finished nap from S to E

def test_add_a_nap_in_a_quiet_gap():
    assert check([point("bottle", "Formula", 120), sleep(30, 10)], "add", NOW, start=ago(100), end=ago(50))["ok"]


def test_add_a_nap_over_a_feed_suggests_ending_at_the_feed():
    result = check([point("bottle", "Formula", 70)], "add", NOW, start=ago(100), end=ago(50))
    assert result["reason"] == "awake_during" and result["suggest"] == {"action": "add", "start": ago(100), "end": ago(70)}


def test_add_a_nap_overlapping_another_nap():
    result = check([sleep(60, 40)], "add", NOW, start=ago(90), end=ago(50))
    assert result["reason"] == "overlaps_sleep" and result["suggest"]["end"] == ago(60)


def test_add_a_nap_that_ends_before_it_starts():
    assert check([], "add", NOW, start=ago(10), end=ago(20))["reason"] == "before_start"


def test_a_diaper_exactly_at_the_end_of_a_nap_is_fine():
    assert check([point("wet diaper", "Diaper", 50)], "add", NOW, start=ago(100), end=ago(50))["ok"]


# ---- restart: end the running sleep at E, start a new one at S2

def test_restart_checks_both_parts():
    running = sleep(90)
    assert check([running], "restart", NOW, end=ago(30), start=ago(20), running=running)["ok"]
    assert check([running, point("wet diaper", "Diaper", 40)], "restart", NOW, end=ago(30), start=ago(20),
                 running=running)["reason"] == "awake_during"
    assert check([running, point("wet diaper", "Diaper", 10)], "restart", NOW, end=ago(30), start=ago(20),
                 running=running)["reason"] == "awake_after"
    assert check([running], "restart", NOW, end=ago(20), start=ago(30), running=running)["reason"] == "before_start"


# ---- care: something awake at T

def test_care_inside_a_finished_nap_clashes():
    result = check([sleep(60, 20)], "care", NOW, start=ago(40))
    assert result["reason"] == "inside_sleep" and not result["ok"]


def test_care_during_a_running_sleep_means_the_baby_woke_up():
    running = sleep(60)
    result = check([running], "care", NOW, start=ago(10), running=running)
    assert result["reason"] == "sleep_running" and result["suggest"] == {"action": "stop", "start": ago(60), "end": ago(10)}


def test_care_outside_any_sleep_is_fine():
    assert check([sleep(60, 40)], "care", NOW, start=ago(10))["ok"]


# ---- the timeline as the database gives it

def record(object_type, object_id, minutes_ago, **fields):
    time = (datetime.now(UTC) - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%d %H:%M:%S +0000")
    return {**COMMON, "BCObjectType": object_type, "objectID": object_id, "time": time, "timestamp": time, **fields}


def test_the_database_timeline_reproduces_the_bug(tracker, apply):
    apply(record("Diaper", "D1", 11, status=0, amount=2))
    apply(record("Sleep", "S1", 7, duration=1))
    apply(record("Sleep", "ORPHAN", 30, duration=0))  # the open sleep the bug left behind
    apply(record("Sleep", "S3", 3, duration=1))
    apply(record("Nursing", "N", 120, leftDuration=10, rightDuration=5, bothDuration=0))
    tl = tracker.db.get_sleep_timeline(AVA)
    by_id = {e["object_id"]: e for e in tl["timeline"]}
    assert [e["object_id"] for e in tl["timeline"]] == ["N", "ORPHAN", "D1", "S1", "S3"]
    assert by_id["N"]["end"] - by_id["N"]["start"] == 15 * 60
    assert by_id["S1"]["end"] - by_id["S1"]["start"] == 60
    # the newest sleep has ended, so nothing is running; the orphan is listed and no longer runs
    assert tl["running"] is None
    assert [e["object_id"] for e in tl["unended"]] == ["ORPHAN"] and by_id["ORPHAN"]["end"] == by_id["ORPHAN"]["start"]
    assert by_id["ORPHAN"]["unended"] is True
    # starting again where the orphan started: the orphan does not block, the diaper does
    result = check(tl["timeline"], "start", tl["now"], start=by_id["ORPHAN"]["start"])
    assert not result["ok"] and result["suggest"]["end"] == by_id["D1"]["start"]


def test_the_running_sleep_is_the_newest_unended_one(tracker, apply):
    apply(record("Sleep", "S1", 90, duration=20))
    apply(record("Sleep", "RUN", 30, duration=0))
    tl = tracker.db.get_sleep_timeline(AVA)
    assert tl["running"]["object_id"] == "RUN" and tl["unended"] == []


# ---- what people are told

def clock(ts):
    minutes = (ts - NOW) // 60 + 7 * 60  # NOW is 7:00 AM
    return f"{minutes // 60 % 12 or 12}:{minutes % 60:02d} {'AM' if minutes < 720 else 'PM'}"


def test_the_message_for_the_bug_explains_and_suggests_the_nap():
    from babytracker_client.sleep_rules import message
    timeline = [point("wet diaper", "Diaper", 34), sleep(30, 29, "S1"), point("wet diaper", "Diaper", 29, "D2")]
    result = check(timeline, "start", NOW, start=ago(53))
    assert message("Basil", "start", result, ago(53), None, clock) == (
        "Basil had a wet diaper at 6:26 AM, after 6:07 AM (and 2 more entries). Was this a nap from 6:07 AM to 6:26 AM?")


def test_messages_for_the_other_cases():
    from babytracker_client.sleep_rules import message
    running = sleep(60)
    stop = check([running, point("bottle 4 oz", "Formula", 20)], "stop", NOW, end=ago(0), running=running)
    assert message("Basil", "stop", stop, None, running, clock) == (
        "Basil had a feed (bottle 4 oz) at 6:40 AM, during this nap. Did Basil wake up at 6:40 AM?")
    inside = check([sleep(60, 20)], "start", NOW, start=ago(40))
    assert message("Basil", "start", inside, ago(40), None, clock) == "6:20 AM is inside Basil's nap from 6:00 AM to 6:40 AM. Pick another time."
    asleep = check([running], "start", NOW, start=ago(10))
    assert message("Basil", "start", asleep, ago(10), running, clock) == (
        'Basil has been asleep since 6:00 AM. Choose "Stop sleep" or "Start a new nap".')
    care = check([running], "care", NOW, start=ago(10), running=running)
    assert message("Basil", "care", care, ago(10), running, clock) == "Basil has been asleep since 6:00 AM. Did Basil wake up at 6:50 AM?"
    early = check([running], "stop", NOW, end=ago(70), running=running)
    assert message("Basil", "stop", early, None, running, clock) == "That is before the sleep started (6:00 AM). Pick a later wake-up time."
    assert message("Basil", "stop", check([], "stop", NOW, end=NOW), None, None, clock) == "Basil is not asleep, so there is no sleep to stop."
    assert message("Basil", "start", check([], "start", NOW, start=NOW), NOW, None, clock) == ""
    over = check([sleep(30, 10)], "start", NOW, start=ago(60))
    assert message("Basil", "start", over, ago(60), None, clock) == (
        "Basil already has a nap from 6:30 AM to 6:50 AM, after 6:00 AM. Was this a nap from 6:00 AM to 6:30 AM?")
