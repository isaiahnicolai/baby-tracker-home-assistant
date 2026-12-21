"""Logging records: the right baby, the app's formats, and the upload queue."""
from datetime import UTC

from helpers import AVA, IPHONE, MILESTONE, OURS, TWIN, VACCINE


def test_keeps_its_own_device_identity(tracker):
    # Older versions adopted another device's UUID (usually a phone)
    assert tracker.api.device_uuid == OURS


def test_records_go_to_the_chosen_baby(tracker, server, query):
    result = tracker.add_diaper(TWIN, None, pee=True, poo=True)
    assert result["status"] == "success"
    assert server.uploads[-1]["record"]["baby"]["objectID"] == TWIN
    assert server.uploads[-1]["record"]["status"] == 2
    # Applied locally straight away, not on the next sync
    assert query("SELECT BabyID, Status FROM Diaper WHERE ID=?", (result["objectID"],)) == [(TWIN, 2)]


def test_sleep_end_stays_with_its_baby(tracker, server):
    assert tracker.log_sleep_event(TWIN, is_start=True)["status"] == "success"
    assert tracker.log_sleep_event(TWIN, is_start=False)["status"] == "success"
    end = server.uploads[-1]
    assert end["OPCode"] == "1"
    assert end["record"]["baby"]["objectID"] == TWIN


def test_unknown_baby_is_refused_not_invented(tracker, server):
    result = tracker.add_diaper("NO-SUCH-BABY", None)
    assert result["status"] == "error"
    assert "not found" in result["message"]
    assert server.uploads == []


def test_dry_diaper_is_stored_the_apps_way(tracker, query):
    result = tracker.add_diaper(AVA, None, pee=False, poo=False)
    # Diaper.putValues: dry is wet with amount None; colours/texture unset = 5
    assert query("SELECT Status, Amount, PeeColor, PooColor, Texture FROM Diaper WHERE ID=?",
                 (result["objectID"],)) == [(0, 0, 5, 5, 5)]
    assert tracker.get_last_diaper(AVA)["status"] == "Dry"


def test_offline_records_are_queued_then_uploaded_in_order(tracker, server, query):
    server.online = False
    first = tracker.add_diaper(AVA, None, pee=True)
    second = tracker.add_diaper(TWIN, None, poo=True, pee=False)
    assert first["status"] == second["status"] == "success"
    assert first["queued"] and second["queued"]
    assert query("SELECT COUNT(*) FROM TransactionLog") == [(2,)]

    server.online = True
    assert tracker.sync()["uploaded_transactions"] == 2
    # SyncIDs continue past both the server's count (7) and the seed's counter (43)
    assert [u["SyncID"] for u in server.uploads] == [44, 45]
    assert [u["record"]["objectID"] for u in server.uploads] == [first["objectID"], second["objectID"]]
    assert query("SELECT COUNT(*) FROM TransactionLog") == [(0,)]


def test_session_expiry_logs_in_again(tracker, server):
    server.expire_session_once = True
    assert tracker.add_diaper(AVA, None)["status"] == "success"
    assert len(server.uploads) == 1


def test_pump_has_no_baby(tracker, server, query):
    result = tracker.log_pump(None, 15, 10, 60, 40, False, "")
    sent = server.uploads[-1]["record"]
    assert "baby" not in sent
    assert sent["amount"] == {"englishMeasure": False, "value": 100.0}
    assert query("SELECT LeftAmount, RightAmount, LeftDuration FROM Pump WHERE ID=?",
                 (result["objectID"],)) == [(60.0, 40.0, 15)]


def test_growth_uses_measures_and_omits_unset_values(tracker, server, query):
    result = tracker.log_growth(TWIN, 12.5, 23, 0, True, True, "")
    sent = server.uploads[-1]["record"]
    assert sent["weight"] == {"englishMeasure": True, "value": 12.5}
    assert "head" not in sent
    assert query("SELECT BabyID, Weight, Length, Head FROM Growth WHERE ID=?",
                 (result["objectID"],)) == [(TWIN, 12.5, 23.0, 0)]


def test_milestone_and_vaccine_use_the_apps_field_names(tracker, server, query):
    milestone = tracker.log_milestone(TWIN, MILESTONE, "")
    assert server.uploads[-1]["record"]["milestoneType"]["objectID"] == MILESTONE
    vaccine = tracker.log_vaccine(TWIN, VACCINE, "")
    assert server.uploads[-1]["record"]["vaccineType"]["objectID"] == VACCINE
    assert query("SELECT MilestoneSelectionID FROM Milestone WHERE ID=?", (milestone["objectID"],)) == [(MILESTONE,)]
    assert query("SELECT VaccID, DocVisitID FROM Vaccine WHERE ID=?", (vaccine["objectID"],)) == [(VACCINE, "NotUsed")]


def test_timezone_is_the_standard_offset(tracker, server):
    tracker.add_diaper(AVA, None)
    # America/Chicago without DST, like Java's TimeZone.getRawOffset
    assert server.uploads[-1]["record"]["timezone"] == -21600


def test_other_devices_sync_position_is_untouched(tracker, query):
    tracker.add_diaper(AVA, None)
    assert query("SELECT last_sync_id FROM DeviceSyncInfo WHERE device_uuid=?", (IPHONE,)) in ([], [(0,)])


def test_sleep_can_be_dated_when_it_happened(tracker, server, query):
    from datetime import datetime, timedelta

    fell_asleep = datetime(2026, 3, 1, 9, 0, tzinfo=UTC)
    assert tracker.log_sleep_event(TWIN, is_start=True, time=fell_asleep)["status"] == "success"
    assert query("SELECT Time, Duration FROM Sleep WHERE BabyID=? ORDER BY Time DESC LIMIT 1",
                 (TWIN,)) == [(fell_asleep.timestamp(), 0)]

    # The end can be given as the sync format's text, and works out the duration from the start
    woke = (fell_asleep + timedelta(minutes=90)).strftime("%Y-%m-%d %H:%M:%S +0000")
    assert tracker.log_sleep_event(TWIN, is_start=False, time=woke)["status"] == "success"
    assert server.uploads[-1]["record"]["duration"] == 90
    assert server.uploads[-1]["record"]["time"] == "2026-03-01 09:00:00 +0000"


def test_sleep_cannot_end_before_it_started(tracker):
    from datetime import datetime, timedelta

    started = datetime(2026, 3, 1, 9, 0, tzinfo=UTC)
    assert tracker.log_sleep_event(TWIN, is_start=True, time=started)["status"] == "success"
    result = tracker.log_sleep_event(TWIN, is_start=False, time=started - timedelta(minutes=5))
    assert result["status"] == "error"


def test_a_sleep_ended_within_its_first_minute_is_still_ended(tracker, server, query):
    import time

    assert tracker.log_sleep_event(TWIN, is_start=True)["status"] == "success"
    time.sleep(1.1)  # an update only replaces a record with an older timestamp
    assert tracker.log_sleep_event(TWIN, is_start=False)["status"] == "success"
    # Duration 0 would mean "still sleeping"
    assert server.uploads[-1]["record"]["duration"] == 1
    assert query("SELECT Duration FROM Sleep WHERE BabyID=?", (TWIN,)) == [(1,)]
    assert tracker.is_currently_sleeping(TWIN) is False


def test_ending_a_sleep_counts_whole_minutes_up_to_the_wake_up(tracker, server):
    from datetime import datetime, timedelta

    started = datetime.now(UTC) - timedelta(minutes=10, seconds=40)
    assert tracker.log_sleep_event(TWIN, is_start=True, time=started)["status"] == "success"
    assert tracker.log_sleep_event(TWIN, is_start=False)["status"] == "success"
    assert server.uploads[-1]["record"]["duration"] == 10   # 10 min 40 s: never stored as ending after the wake-up


def test_an_old_unended_sleep_is_not_closed_by_a_new_wake_up(tracker):
    from datetime import datetime, timedelta

    stray = datetime.now(UTC) - timedelta(days=3)
    assert tracker.log_sleep_event(TWIN, is_start=True, time=stray)["status"] == "success"
    result = tracker.log_sleep_event(TWIN, is_start=False)
    assert result["status"] == "error"
    assert "No active sleep" in result["message"]


def test_a_medicine_is_posted_with_its_own_prescription_flag(tracker, apply, server):
    for object_id, prescription in (("MED-RX", True), ("MED-OTC", False)):
        apply({"BCObjectType": "MedicationSelection", "objectID": object_id, "name": object_id,
               "timestamp": "2026-10-30 12:00:00 +0000", "prescription": prescription, "amountPerTime": 2.5,
               "unit": "ml", "interval": 240})

    for med_id, prescription in (("MED-RX", True), ("MED-OTC", False)):
        assert tracker.add_medicine(AVA, None, med_id=med_id, amount=2.5)["status"] == "success"
        selection = server.uploads[-1]["record"]["medicationSelection"]
        assert selection["objectID"] == med_id and selection["prescription"] is prescription


def test_pending_upload_count_is_what_has_not_been_sent(tracker, server):
    assert tracker.pending_upload_count() == 0
    server.online = False
    tracker.add_diaper(AVA, None, pee=True)
    tracker.add_diaper(TWIN, None, pee=True)
    assert tracker.pending_upload_count() == 2
    server.online = True
    tracker.sync()
    assert tracker.pending_upload_count() == 0


def test_a_new_medicine_is_posted_as_the_app_would_and_lands_in_the_table(tracker, server, query):
    result = tracker.create_medicine("Tylenol", amount_per_time=2.5, unit="ml", interval_hours=6, prescription=True)
    assert result["status"] == "success"
    assert len(server.uploads) == 1
    record = server.uploads[0]["record"]
    assert record.pop("timestamp")
    assert record == {
        "BCObjectType": "MedicationSelection", "objectID": result["objectID"], "newFlage": "true",
        "name": "Tylenol", "desc": "", "prescription": True, "amountPerTime": 2.5, "unit": "ml", "interval": 6,
    }
    assert query("SELECT Name, IsPrescription, AmountPerTime, Unit, Interval FROM MedicineSelection WHERE ID=?",
                 (result["objectID"],)) == [("Tylenol", 1, 2.5, "ml", 6)]

    # It is then offered for logging
    assert [m["name"] for m in tracker.get_medicine_selections()] == ["Tylenol"]
    assert tracker.add_medicine(AVA, None, med_id=result["objectID"], amount=2.5)["status"] == "success"
    assert server.uploads[-1]["record"]["medicationSelection"]["objectID"] == result["objectID"]


def test_a_new_food_is_posted_as_the_app_would_and_lands_in_the_table(tracker, server, query):
    result = tracker.create_food("Mango", is_bottle=True)
    assert result["status"] == "success"
    assert len(server.uploads) == 1
    record = server.uploads[0]["record"]
    assert record.pop("timestamp")
    assert record == {
        "BCObjectType": "OtherFeedSelection", "objectID": result["objectID"], "newFlage": "true",
        "name": "Mango", "desc": "", "bottle": True,
    }
    assert query("SELECT Name, IsBottle FROM OtherFeedSelection WHERE ID=?", (result["objectID"],)) == [("Mango", 1)]
    assert [f["name"] for f in tracker.get_other_feed_selections()] == ["Mango"]
    assert tracker.add_other_feed(AVA, None, feed_type_id=result["objectID"], amount=1)["status"] == "success"


def test_creating_a_selection_that_exists_posts_nothing(tracker, server):
    first = tracker.create_medicine("Tylenol")
    food = tracker.create_food("Mango")
    posted = len(server.uploads)
    again = tracker.create_medicine("  tylenol ")
    assert again["status"] == "success" and again["objectID"] == first["objectID"]
    assert "already existed" in again["message"]
    again = tracker.create_food("MANGO")
    assert again["status"] == "success" and again["objectID"] == food["objectID"]
    assert len(server.uploads) == posted


def test_a_selection_needs_a_name(tracker, server):
    for create in (tracker.create_medicine, tracker.create_food):
        assert create("   ")["status"] == "error"
    assert server.uploads == []


def test_a_nap_added_afterwards_is_one_finished_record(tracker, server, query):
    """Found live 2026-12-20: a nap added as a start then an end ended an OLDER open sleep with the same start time
    and left the new start open. With a duration it is one finished record, and other open sleeps are left alone."""
    from datetime import datetime

    fell_asleep = datetime(2026, 3, 1, 6, 7, 50, tzinfo=UTC)
    assert tracker.log_sleep_event(TWIN, is_start=True, time=fell_asleep)["status"] == "success"   # left open by mistake
    left_open = server.uploads[-1]["record"]["objectID"]
    uploads = len(server.uploads)

    assert tracker.log_sleep_event(TWIN, is_start=True, time=fell_asleep, duration=19)["status"] == "success"
    assert len(server.uploads) == uploads + 1                      # one record, no end that could pick the wrong sleep
    nap = server.uploads[-1]
    assert nap["OPCode"] == "0" and nap["record"]["duration"] == 19 and nap["record"]["objectID"] != left_open
    assert query("SELECT Duration FROM Sleep WHERE ID=?", (nap["record"]["objectID"],)) == [(19,)]
    assert query("SELECT Duration FROM Sleep WHERE ID=?", (left_open,)) == [(0,)]   # untouched


def test_a_finished_nap_needs_a_real_length(tracker, server):
    uploads = len(server.uploads)
    for bad in (0, 0.2, 1441):
        assert tracker.log_sleep_event(TWIN, is_start=True, duration=bad)["status"] == "error"
    assert tracker.log_sleep_event(TWIN, is_start=False, duration=30)["status"] == "error"   # an end has no duration
    assert len(server.uploads) == uploads                         # nothing sent


def test_end_one_open_sleep_in_place_keeps_its_start_and_note(tracker, server, query):
    """Close a sleep left open by mistake (2026-12-20): that record, by its objectID, not whichever is newest."""
    from datetime import datetime, timedelta

    forgot = datetime(2026, 3, 1, 6, 7, 50, tzinfo=UTC)
    assert tracker.log_sleep_event(TWIN, is_start=True, time=forgot, note="HA · epipen")["status"] == "success"
    orphan = server.uploads[-1]["record"]["objectID"]
    assert tracker.log_sleep_event(TWIN, is_start=True, time=forgot + timedelta(hours=2))["status"] == "success"
    newest = server.uploads[-1]["record"]["objectID"]
    import time
    time.sleep(1.1)  # an update only replaces a record with an older timestamp

    result = tracker.end_sleep(TWIN, orphan, forgot + timedelta(minutes=19))
    assert result["status"] == "success" and result["duration"] == 19
    sent = server.uploads[-1]
    assert sent["OPCode"] == "1" and sent["record"]["objectID"] == orphan
    assert sent["record"]["time"] == "2026-03-01 06:07:50 +0000" and sent["record"]["note"] == "HA · epipen"
    assert query("SELECT Duration FROM Sleep WHERE ID=?", (orphan,)) == [(19,)]
    assert query("SELECT Duration FROM Sleep WHERE ID=?", (newest,)) == [(0,)]   # the newest is left running


def test_end_sleep_refuses_what_it_cannot_do(tracker, server):
    from datetime import datetime, timedelta

    start = datetime(2026, 3, 1, 9, 0, tzinfo=UTC)
    tracker.log_sleep_event(TWIN, is_start=True, time=start)
    sid = server.uploads[-1]["record"]["objectID"]
    uploads = len(server.uploads)
    assert tracker.end_sleep(TWIN, sid, start - timedelta(minutes=1))["status"] == "error"     # before it started
    assert tracker.end_sleep(TWIN, sid, start + timedelta(hours=25))["status"] == "error"     # over a day
    assert tracker.end_sleep(AVA, sid, start + timedelta(minutes=5))["status"] == "error"     # another baby's
    assert tracker.end_sleep(TWIN, "NO-SUCH", start + timedelta(minutes=5))["status"] == "error"
    assert len(server.uploads) == uploads
    import time
    time.sleep(1.1)  # an update only replaces a record with an older timestamp
    assert tracker.end_sleep(TWIN, sid, start + timedelta(minutes=30))["status"] == "success"
    assert tracker.end_sleep(TWIN, sid, start + timedelta(minutes=40))["status"] == "error"   # already ended


# --- audit 2026-12-20: what the writes themselves refuse ------------------------------------------------------


def _ago(**kw):
    from datetime import datetime, timedelta
    return datetime.now(UTC) - timedelta(**kw)


def test_a_finished_nap_needs_its_start_and_cannot_end_in_the_future(tracker, server):
    uploads = len(server.uploads)
    no_time = tracker.log_sleep_event(TWIN, is_start=True, duration=45)      # would have run from now into the future
    assert no_time["status"] == "error" and "began" in no_time["message"]
    future = tracker.log_sleep_event(TWIN, is_start=True, time=_ago(minutes=20), duration=45)
    assert future["status"] == "error" and "future" in future["message"]
    assert len(server.uploads) == uploads
    assert tracker.log_sleep_event(TWIN, is_start=True, time=_ago(minutes=50), duration=45)["status"] == "success"


def test_no_time_in_the_future_for_a_start_a_stop_or_an_end(tracker, server):
    uploads = len(server.uploads)
    assert tracker.log_sleep_event(TWIN, is_start=True, time=_ago(minutes=-30))["status"] == "error"
    assert tracker.log_sleep_event(TWIN, is_start=True, time=_ago(minutes=40))["status"] == "success"
    oid = server.uploads[-1]["record"]["objectID"]
    uploads = len(server.uploads)
    assert tracker.log_sleep_event(TWIN, is_start=False, time=_ago(hours=-3))["status"] == "error"
    later = tracker.end_sleep(TWIN, oid, _ago(hours=-3))                        # a wrong AM/PM in the picker
    assert later["status"] == "error" and "hasn't happened" in later["message"]
    assert len(server.uploads) == uploads


def test_never_a_second_sleep_inside_one_that_is_still_open(tracker, server, query):
    """The open-sleep rule is kept by the write itself, not only advised by check_sleep (no force gets past it)."""
    assert tracker.log_sleep_event(TWIN, is_start=True, time=_ago(minutes=60))["status"] == "success"   # running
    uploads = len(server.uploads)
    nap = tracker.log_sleep_event(TWIN, is_start=True, time=_ago(minutes=30), duration=10)
    assert nap["status"] == "error" and "still open" in nap["message"]
    again = tracker.log_sleep_event(TWIN, is_start=True)                         # Start sleep while asleep
    assert again["status"] == "error" and "still open" in again["message"]
    assert len(server.uploads) == uploads
    assert query("SELECT COUNT(*) FROM Sleep WHERE BabyID=? AND Time > ?", (TWIN, int(_ago(minutes=90).timestamp()))) == [(1,)]
    # ended, a nap after it is fine, and a restart (end, then a new start) still works
    import time
    time.sleep(1.1)  # an update only replaces a record with an older timestamp
    assert tracker.log_sleep_event(TWIN, is_start=False, time=_ago(minutes=40))["status"] == "success"
    assert tracker.log_sleep_event(TWIN, is_start=True, time=_ago(minutes=30), duration=10)["status"] == "success"
    assert tracker.log_sleep_event(TWIN, is_start=True, time=_ago(minutes=5))["status"] == "success"


def test_stop_sleep_ends_only_the_newest_sleep_never_an_older_forgotten_one(tracker, server, query, apply):
    """Audit 2026-12-20: with a sleep left open at 8:00 and a finished nap at 1:00, Stop ended the 8:00 sleep with
    hours of sleep. The running sleep is the newest one, as the sensors and check_sleep see it."""
    from helpers import COMMON
    stamp = lambda d: d.strftime("%Y-%m-%d %H:%M:%S +0000")  # noqa: E731
    assert tracker.log_sleep_event(AVA, is_start=True, time=_ago(hours=6))["status"] == "success"      # forgotten
    forgotten = server.uploads[-1]["record"]["objectID"]
    apply({**COMMON, "BCObjectType": "Sleep", "objectID": "PHONE-NAP", "time": stamp(_ago(hours=1)),
           "timestamp": stamp(_ago(minutes=30)), "duration": 30})                  # a finished nap from a phone
    uploads = len(server.uploads)
    stop = tracker.log_sleep_event(AVA, is_start=False)
    assert stop["status"] == "error" and "No sleep is running" in stop["message"]
    assert len(server.uploads) == uploads
    assert query("SELECT Duration FROM Sleep WHERE ID=?", (forgotten,)) == [(0,)]


def test_stopping_a_sleep_keeps_the_note_it_was_started_with(tracker, server, query):
    """Found live 2026-12-20: Stop replaced the sleep's note ("HA · epipen") with the stop's ("HA · audit test").
    The app keeps a sleep's note when it ends; a note given with the stop goes on a new line after it."""
    import time
    assert tracker.log_sleep_event(AVA, is_start=True, time=_ago(minutes=30), note="HA · epipen\nteething")["status"] == "success"
    oid = server.uploads[-1]["record"]["objectID"]
    time.sleep(1.1)
    assert tracker.log_sleep_event(AVA, is_start=False, note="HA · dayja")["status"] == "success"
    assert server.uploads[-1]["record"]["note"] == "HA · epipen\nteething\nHA · dayja"
    assert query("SELECT Note FROM Sleep WHERE ID=?", (oid,)) == [("HA · epipen\nteething\nHA · dayja",)]

    assert tracker.log_sleep_event(AVA, is_start=True, time=_ago(minutes=20), note="HA · epipen")["status"] == "success"
    time.sleep(1.1)
    assert tracker.log_sleep_event(AVA, is_start=False)["status"] == "success"            # no note: the start's stays
    assert server.uploads[-1]["record"]["note"] == "HA · epipen"


# --- review 2026-12-20 (second round) ------------------------------------------------------------------------


def test_a_new_nap_right_at_the_wake_up_is_never_inside_the_old_one(tracker, server, query):
    """A sleep started at :20 s and ended at T was stored ending at T+20 s (nearest minute), so a restart's new nap at
    T was refused, after the old one had already been ended. Whole minutes up to T never pass it."""
    import time
    from babytracker_client import sleep_rules
    start = _ago(minutes=40, seconds=40)
    assert tracker.log_sleep_event(AVA, is_start=True, time=start)["status"] == "success"
    time.sleep(1.1)
    woke = _ago(minutes=10)
    assert tracker.log_sleep_event(AVA, is_start=False, time=woke)["status"] == "success"
    tl = tracker.db.get_sleep_timeline(AVA)
    ended = [e for e in tl["timeline"] if e["object_type"] == "Sleep"][-1]["end"]
    assert ended <= woke.timestamp()
    assert sleep_rules.check(tl["timeline"], "start", tl["now"], start=woke.timestamp())["ok"]
    assert sleep_rules.check(tl["timeline"], "care", tl["now"], start=woke.timestamp())["ok"]
    assert tracker.log_sleep_event(AVA, is_start=True, time=woke)["status"] == "success"


def test_a_running_sleep_blocks_any_later_start_even_after_a_diaper(tracker, server, apply):
    """The write's guard only covered a running sleep up to the next thing logged; a start after a diaper got through."""
    from helpers import COMMON
    stamp = lambda d: d.strftime("%Y-%m-%d %H:%M:%S +0000")  # noqa: E731
    assert tracker.log_sleep_event(AVA, is_start=True, time=_ago(minutes=60))["status"] == "success"
    apply({**COMMON, "BCObjectType": "Diaper", "objectID": "PHONE-DIAPER", "time": stamp(_ago(minutes=30)),
           "timestamp": stamp(_ago(minutes=30)), "status": 0, "amount": 2})
    uploads = len(server.uploads)
    later = tracker.log_sleep_event(AVA, is_start=True, time=_ago(minutes=10))
    assert later["status"] == "error" and "still open" in later["message"]
    assert len(server.uploads) == uploads


def test_half_a_minute_is_a_minute(tracker, server):
    assert tracker.log_sleep_event(TWIN, is_start=True, time=_ago(minutes=5), duration=0.5)["status"] == "success"
    assert server.uploads[-1]["record"]["duration"] == 1


def test_a_stopped_sleeps_length_is_uploaded_as_a_whole_number(tracker, server):
    """The times are REAL columns, so floor division gave 10.0; the app sends an int (review 2026-12-21)."""
    import time
    assert tracker.log_sleep_event(AVA, is_start=True, time=_ago(minutes=10, seconds=40))["status"] == "success"
    time.sleep(1.1)
    assert tracker.log_sleep_event(AVA, is_start=False, time=_ago(seconds=0))["status"] == "success"
    duration = server.uploads[-1]["record"]["duration"]
    assert duration == 10 and type(duration) is int
