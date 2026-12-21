"""With sync_before_write, a write sees what the other devices did first."""
from datetime import UTC, datetime, timedelta

import pytest
from helpers import AVA, COMMON, EMAIL, IPHONE, OURS

from babytracker_client import BabyTracker


def stamp(minutes_ago):
    return (datetime.now(UTC) - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%d %H:%M:%S +0000")


def sleep(object_id, minutes_ago, duration=0):
    return {**COMMON, "BCObjectType": "Sleep", "objectID": object_id, "time": stamp(minutes_ago),
            "timestamp": stamp(minutes_ago), "duration": duration}


def diaper(object_id, minutes_ago):
    return {**COMMON, "BCObjectType": "Diaper", "objectID": object_id, "time": stamp(minutes_ago),
            "timestamp": stamp(minutes_ago), "status": 0, "amount": 2}


def device_listings(server):
    """How many times the client asked the server which devices have news (once per sync)."""
    return sum(1 for method, path in server.requests if (method, path) == ("GET", "/account/device"))


@pytest.fixture
def syncing(app_db, server):
    """A tracker that syncs before writing, as the Home Assistant integration builds it."""
    tracker = BabyTracker(db_path=str(app_db), time_zone="America/Chicago", sync_before_write=True)
    assert tracker.authenticate(EMAIL, "pw", OURS)["status"] == "success"
    return tracker


# --- the sleep a phone started that this copy has not heard of --------------------------------


def test_a_sleep_another_device_just_started_can_be_ended(syncing, server, query):
    server.publish(IPHONE, [sleep("PHONE-NAP", minutes_ago=30)])
    result = syncing.log_sleep_event(AVA, is_start=False)
    assert result["status"] == "success"
    # The update went up for the phone's record, with a duration
    sent = server.uploads[-1]
    assert sent["OPCode"] == "1" and sent["record"]["objectID"] == "PHONE-NAP"
    assert query("SELECT Duration FROM Sleep WHERE ID='PHONE-NAP'")[0][0] >= 29


def test_without_the_option_the_copy_stays_as_stale_as_before(tracker, server):
    server.publish(IPHONE, [sleep("PHONE-NAP", minutes_ago=30)])
    result = tracker.log_sleep_event(AVA, is_start=False)
    assert result["status"] == "error"
    assert server.uploads == []


def test_the_message_says_what_to_do_when_no_sleep_is_found(syncing):
    result = syncing.log_sleep_event(AVA, is_start=False)
    assert result["status"] == "error"
    assert "No active sleep session found" in result["message"]
    assert "try again" in result["message"]


def test_a_sleep_ended_elsewhere_is_not_ended_again(syncing, server):
    server.publish(IPHONE, [sleep("PHONE-NAP", minutes_ago=30)])
    ended = {**sleep("PHONE-NAP", minutes_ago=30, duration=25), "timestamp": stamp(5)}  # a newer write
    server.publish(IPHONE, [ended], op=1)
    assert syncing.log_sleep_event(AVA, is_start=False)["status"] == "error"
    assert server.uploads == []


# --- undo -------------------------------------------------------------------------------------


def test_undo_acts_on_the_newest_record_as_the_other_devices_see_it(syncing, server, query):
    ours = syncing.add_diaper(AVA, None)
    assert ours["status"] == "success"
    server.publish(IPHONE, [diaper("PHONE-DIAPER", minutes_ago=-1)])  # newer than ours
    syncing._last_good_sync = None  # the 5 s window of the write above has not passed in a test
    result = syncing.undo_last(AVA)
    assert result["status"] == "success"
    assert result["deleted"]["object_id"] == "PHONE-DIAPER"
    assert query("SELECT COUNT(*) FROM Diaper WHERE ID=?", (ours["objectID"],)) == [(1,)]


# --- offline ----------------------------------------------------------------------------------


def test_a_failed_sync_does_not_stop_the_write_it_is_queued(syncing, server, query):
    server.online = False
    result = syncing.add_diaper(AVA, None)
    assert result["status"] == "success" and result["queued"]
    assert query("SELECT COUNT(*) FROM Diaper WHERE ID=?", (result["objectID"],)) == [(1,)]
    server.online = True
    assert syncing.sync()["status"] == "success"
    assert server.uploads[-1]["record"]["objectID"] == result["objectID"]


def test_a_failed_sync_is_logged_as_a_warning(syncing, server, caplog):
    server.online = False
    syncing.add_diaper(AVA, None)
    assert "Sync before write failed" in caplog.text


# --- how often it syncs -----------------------------------------------------------------------


def test_a_burst_of_writes_syncs_once(syncing, server):
    before = device_listings(server)
    syncing.add_diaper(AVA, None)
    syncing.add_diaper(AVA, None)
    syncing.add_formula(AVA, None, amount=3, is_english_measure=True)
    assert device_listings(server) - before == 1


def test_a_sync_that_just_succeeded_counts(syncing, server):
    assert syncing.sync()["status"] == "success"  # the poll
    before = device_listings(server)
    syncing.add_diaper(AVA, None)
    assert device_listings(server) == before


def test_it_syncs_again_once_the_window_has_passed(syncing, server):
    syncing.add_diaper(AVA, None)
    before = device_listings(server)
    syncing._last_good_sync -= 60
    syncing.add_diaper(AVA, None)
    assert device_listings(server) - before == 1


def test_a_failed_sync_does_not_count_as_fresh(syncing, server):
    server.online = False
    syncing.add_diaper(AVA, None)
    server.online = True
    before = device_listings(server)
    syncing.add_diaper(AVA, None)
    assert device_listings(server) - before == 1


# --- the lock and the defaults ----------------------------------------------------------------


def test_the_sync_runs_inside_the_writes_lock(syncing, monkeypatch):
    held = []
    real_sync = syncing.sync
    monkeypatch.setattr(syncing, "sync", lambda *a, **k: held.append(syncing._lock._is_owned()) or real_sync(*a, **k))
    syncing.add_diaper(AVA, None)
    assert held == [True]


def test_it_is_off_unless_asked_for(tracker, server):
    before = device_listings(server)
    tracker.add_diaper(AVA, None)
    assert device_listings(server) == before


def test_a_signed_out_tracker_just_reports_it(app_db, server):
    tracker = BabyTracker(db_path=str(app_db), time_zone="America/Chicago", sync_before_write=True)
    assert tracker.add_diaper(AVA, None)["status"] == "error"
    assert server.requests == []


def test_ending_a_forgotten_sleep_sees_what_a_phone_did_first(syncing, server, query):
    """Audit 2026-12-20: end_sleep wrote without the lock and the sync before it, so a phone's newer end and
    note were overwritten by HA's stale copy. Now it syncs first and finds the sleep already ended."""
    server.publish(IPHONE, [{**sleep("PHONE-NAP", minutes_ago=90), "note": "first"}])
    syncing.sync()
    assert query("SELECT Duration FROM Sleep WHERE ID='PHONE-NAP'") == [(0,)]
    ended = {**sleep("PHONE-NAP", minutes_ago=90, duration=20), "note": "woke crying", "timestamp": stamp(1)}
    server.publish(IPHONE, [ended], op=1)
    syncing._last_good_sync = None
    result = syncing.end_sleep(AVA, "PHONE-NAP")
    assert result["status"] == "error" and "already ended" in result["message"]
    assert server.uploads == []
    assert query("SELECT Duration, Note FROM Sleep WHERE ID='PHONE-NAP'") == [(20, "woke crying")]
