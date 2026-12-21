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


def test_a_sleep_left_open_by_mistake_blocks_nothing_after_its_window():
    # its window ends at the diaper 10 min ago; a sleep started after that is not held up by it
    orphan = {**sleep(30, 30, "ORPHAN"), "unended": True}
    assert check([orphan, point("wet diaper", "Diaper", 10)], "start", NOW, start=ago(5))["ok"]
    assert check([orphan, point("wet diaper", "Diaper", 10)], "add", NOW, start=ago(9), end=ago(2))["ok"]


# ---- a new sleep inside an open sleep's window is that sleep: end it instead (owner, 2026-12-20)

def test_the_case_of_2026_12_20_a_nap_at_the_start_of_a_forgotten_sleep_ends_it():
    # 6:07 left open, a diaper at 6:26; "add a nap 6:07 to 6:26" must end the 6:07 sleep, not write another
    orphan = {**sleep(30, 30, "ORPHAN"), "unended": True}
    result = check([orphan, point("wet diaper", "Diaper", 11)], "add", NOW, start=ago(30), end=ago(11))
    assert result["ok"] is False and result["reason"] == "open_sleep"
    assert result["suggest"] == {"action": "end", "object_id": "ORPHAN", "start": ago(30), "end": ago(11)}
    assert result["conflicts"][0]["object_id"] == "ORPHAN" and result["conflicts"][0]["end"] is None


def test_a_nap_starting_later_inside_the_window_also_ends_it():
    orphan = {**sleep(60, 60, "ORPHAN"), "unended": True}
    result = check([orphan, point("wet diaper", "Diaper", 10)], "add", NOW, start=ago(40), end=ago(20))
    assert result["reason"] == "open_sleep" and result["suggest"]["end"] == ago(20)


def test_the_end_is_held_to_the_next_thing_logged():
    # a nap that runs past the diaper ends the open sleep at the diaper, when the baby was awake
    orphan = {**sleep(60, 60, "ORPHAN"), "unended": True}
    result = check([orphan, point("wet diaper", "Diaper", 30)], "add", NOW, start=ago(60), end=ago(10))
    assert result["suggest"]["end"] == ago(30)


def test_a_nap_starting_before_the_open_sleep_follows_the_usual_rules():
    orphan = {**sleep(30, 30, "ORPHAN"), "unended": True}
    assert check([orphan], "add", NOW, start=ago(50), end=ago(40))["ok"]


def test_starting_inside_a_forgotten_sleeps_window_offers_to_end_it():
    orphan = {**sleep(30, 30, "ORPHAN"), "unended": True}
    result = check([orphan, point("wet diaper", "Diaper", 10)], "start", NOW, start=ago(20))
    assert result["reason"] == "open_sleep" and result["suggest"]["end"] == ago(10)   # it lasted until the diaper
    old = {**sleep(2000, 2000, "OLD"), "unended": True}   # over a day old with nothing after it: at most a day long
    assert check([old], "start", NOW, start=ago(100))["suggest"]["end"] == ago(2000 - 1440)   # (end_sleep refuses longer)


def test_a_nap_added_inside_the_running_sleep_ends_the_running_sleep():
    running = sleep(60, None, "RUN")
    result = check([running], "add", NOW, start=ago(60), end=ago(20), running=running)
    assert result["reason"] == "open_sleep"
    assert result["suggest"] == {"action": "end", "object_id": "RUN", "start": ago(60), "end": ago(20)}


def test_starting_while_a_sleep_runs_is_still_stop_or_new_nap():
    running = sleep(60, None, "RUN")
    assert check([running], "start", NOW, start=ago(10), running=running)["reason"] == "inside_sleep"


def test_too_short_to_end_there_gives_no_suggestion():
    orphan = {**sleep(30, 30, "ORPHAN"), "unended": True}
    result = check([orphan], "add", NOW, start=ago(30), end=ago(29.5))
    assert result["reason"] == "open_sleep" and result["suggest"] is None


# ---- end: one open sleep ends at E

def test_end_a_forgotten_sleep_when_nothing_is_in_between():
    orphan = {**sleep(30, 30, "ORPHAN"), "unended": True}
    assert check([orphan, point("wet diaper", "Diaper", 11)], "end", NOW, end=ago(11), running=orphan)["ok"]


def test_end_after_a_diaper_suggests_the_diaper():
    orphan = {**sleep(60, 60, "ORPHAN"), "unended": True}
    result = check([orphan, point("wet diaper", "Diaper", 30)], "end", NOW, end=ago(10), running=orphan)
    assert result["reason"] == "awake_during"
    assert result["suggest"] == {"action": "end", "object_id": "ORPHAN", "start": ago(60), "end": ago(30)}


def test_end_before_it_started_or_with_nothing_open():
    orphan = {**sleep(30, 30, "ORPHAN"), "unended": True}
    assert check([orphan], "end", NOW, end=ago(40), running=orphan)["reason"] == "before_start"
    assert check([], "end", NOW, end=ago(0))["reason"] == "not_open"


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
    # starting again where the orphan started: that is the orphan, so end it, at the diaper (when the baby was awake)
    result = check(tl["timeline"], "start", tl["now"], start=by_id["ORPHAN"]["start"])
    assert result["reason"] == "open_sleep"
    assert result["suggest"]["object_id"] == "ORPHAN" and result["suggest"]["end"] == by_id["D1"]["start"]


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


def test_the_message_for_an_open_sleep_offers_to_end_it():
    from babytracker_client.sleep_rules import message
    orphan = {**sleep(53, 53, "ORPHAN"), "unended": True}   # 6:07 AM
    result = check([orphan, point("wet diaper", "Diaper", 34)], "add", NOW, start=ago(53), end=ago(34))
    assert message("Basil", "add", result, ago(53), None, clock) == \
        "Basil has a sleep from 6:07 AM that was never ended. End that sleep at 6:26 AM instead?"
    running = sleep(53, None, "RUN")
    result = check([running], "add", NOW, start=ago(53), end=ago(34), running=running)
    assert message("Basil", "add", result, ago(53), running, clock) == \
        "Basil has been asleep since 6:07 AM. End that sleep at 6:26 AM instead?"


# --- audit 2026-12-20 ---------------------------------------------------------------------------------------


def test_a_start_just_now_while_asleep_is_inside_that_sleep():
    """check(start at now) with a sleep running answered ok: the running sleep 'ended' now and nothing was > now."""
    running = {"object_type": "Sleep", "object_id": "R", "kind": "sleep", "start": 1000, "end": None}
    r = check([running], "start", 5000, start=5000)
    assert not r["ok"] and r["reason"] == "inside_sleep"


def test_a_bath_counts_as_awake_though_it_is_an_activity():
    """Baths are written as an activity named Bath (the apps have no bath screen); one during a nap is in the way."""
    bath = {"object_type": "OtherActivity", "object_id": "B", "kind": "bath 10 min", "start": 3000, "end": 3000}
    tummy = {"object_type": "OtherActivity", "object_id": "T", "kind": "tummy time", "start": 3500, "end": 3500}
    r = check([bath, tummy], "add", 9000, start=2000, end=4000)
    assert not r["ok"] and [c["object_id"] for c in r["conflicts"]] == ["B"]


def test_a_bath_with_a_length_spans_it():
    bath = {"object_type": "OtherActivity", "object_id": "B", "kind": "bath 15 min", "start": 3000, "end": 3900}
    r = check([bath], "add", 9000, start=3500, end=5000)       # a nap from inside the bath
    assert not r["ok"] and [c["object_id"] for c in r["conflicts"]] == ["B"]


def test_ending_a_sleep_forgotten_long_ago_is_suggested_within_a_day():
    """Left open 30 h ago with nothing after it: "End that sleep at <now>" was refused by end_sleep (over a day)."""
    old = {"object_type": "Sleep", "object_id": "OLD", "kind": "sleep", "start": 0, "end": 0, "unended": True}
    r = check([old], "add", 30 * 3600, start=20 * 3600, end=21 * 3600)
    assert r["reason"] == "open_sleep" and r["suggest"]["end"] <= 86400
