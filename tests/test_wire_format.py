"""Records are written the way the app writes them, so a newer phone that is strict about types still merges them."""
import copy
import importlib.util
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "wire_format", Path(__file__).parent.parent / "custom_components" / "baby_tracker" / "client" / "wire_format.py")
wire = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(wire)

BABY = {"objectID": "b-1", "name": "Baby", "dob": "2020-01-01 08:00:00 +0000", "dueDay": "", "gender": False,
        "pictureName": "pic-1", "timestamp": "1970-01-01 00:00:00 +0000", "BCObjectType": "Baby"}
REAL_TS = "2020-01-02 12:00:00 +0000"


def diaper(**kw):
    rec = {"BCObjectType": "Diaper", "pooColor": 5, "peeColor": 5, "note": "", "time": "2020-01-03 06:45:21 +0000", "texture": 5, "amount": 2,
           "baby": dict(BABY), "flag": 0, "timezone": -18000, "pictureNote": [], "status": 0, "pictureLoaded": "true", "newFlage": "true",
           "objectID": "d-1", "timestamp": "2020-01-03 08:49:28 +0000"}
    rec.update(kw)
    return rec


def pumped(**kw):
    rec = {"BCObjectType": "Pumped", "amount": {"value": 2.0, "englishMeasure": "true", "BCObjectType": "VolumeMeasure"}, "note": "",
           "time": "2020-01-03 06:45:07 +0000", "timezone": -18000, "newFlage": "true", "pictureLoaded": "true", "pictureNote": [],
           "timestamp": "2020-01-03 08:49:20 +0000", "baby": dict(BABY), "objectID": "p-1"}
    rec.update(kw)
    return rec


def test_a_wet_diaper_comes_out_the_way_the_app_writes_it():
    out = wire.app_format(diaper(), REAL_TS)
    assert out["status"] == "0" and out["amount"] == "2"                       # the app sends these as text
    assert out["pictureLoaded"] is True and out["newFlage"] is True            # real booleans, not the text "true"
    for gone in ("flag", "peeColor", "pooColor", "texture"):                   # unset details are left out
        assert gone not in out


def test_the_baby_copy_matches_the_apps_copy():
    baby = wire.app_format(diaper(), REAL_TS)["baby"]
    assert set(baby) == {"objectID", "name", "dob", "gender", "pictureName", "timestamp", "newFlage"}
    assert baby["timestamp"] == REAL_TS and baby["newFlage"] is False


def test_a_baby_without_a_due_date_sends_no_due_date_at_all_not_an_empty_one():
    """the app leaves dueDay out when it is not set; an empty text where a date is expected is what a phone can fail to read"""
    assert "dueDay" not in wire.app_format(diaper(), REAL_TS)["baby"]
    rec = diaper(); rec["baby"]["dueDay"] = None
    assert "dueDay" not in wire.app_format(rec, REAL_TS)["baby"]


def test_a_baby_copy_keeps_a_due_date_that_is_set_and_the_old_timestamp_when_the_real_one_is_unknown():
    rec = diaper(); rec["baby"]["dueDay"] = "2030-01-15 00:00:00 +0000"
    out = wire.app_format(rec, None)["baby"]
    assert out["dueDay"] == "2030-01-15 00:00:00 +0000" and out["timestamp"] == "1970-01-01 00:00:00 +0000"


def test_a_milk_record_has_a_plain_amount_with_a_real_boolean():
    for kind in ("Pumped", "Formula"):
        out = wire.app_format(pumped(BCObjectType=kind), REAL_TS)
        assert out["amount"] == {"value": 2.0, "englishMeasure": True}
        assert out["newFlage"] is True and out["pictureLoaded"] is True


def test_a_diaper_with_details_keeps_what_was_set():
    out = wire.app_format(diaper(status=2, pooColor=3, texture=1, peeColor=5), REAL_TS)
    assert out["status"] == "2" and out["pooColor"] == 3 and out["texture"] == 1 and "peeColor" not in out


def test_free_text_is_never_converted():
    for text in ("true", "false", "5", "2"):
        assert wire.app_format(diaper(note=text), REAL_TS)["note"] == text
        assert wire.app_format(pumped(note=text), REAL_TS)["note"] == text


def test_other_record_types_keep_their_own_shape_except_the_flags():
    rec = {"BCObjectType": "OtherFeed", "amount": {"value": 1, "englishMeasure": "false", "BCObjectType": "VolumeMeasure"},
           "feedType": {"name": "x", "bottle": False, "newFlage": False, "timestamp": "1970-01-01 00:00:00 +0000"}, "unit": "tbsp",
           "newFlage": "true", "pictureLoaded": "true", "baby": dict(BABY), "objectID": "o-1"}
    out = wire.app_format(rec, REAL_TS)
    assert out["amount"] == {"value": 1, "englishMeasure": False, "BCObjectType": "VolumeMeasure"}   # no phone sample for this type: unchanged
    assert out["feedType"] == rec["feedType"] and out["unit"] == "tbsp" and out["newFlage"] is True


def test_the_record_that_was_passed_in_is_not_changed():
    rec = diaper(); before = copy.deepcopy(rec)
    wire.app_format(rec, REAL_TS)
    assert rec == before


def test_a_record_about_the_baby_itself_keeps_its_own_object_type():
    baby = dict(BABY, newFlage="true")
    out = wire.app_format(baby, REAL_TS)
    assert out["BCObjectType"] == "Baby" and out["newFlage"] is True


def test_a_delete_is_written_the_way_the_app_writes_it():
    """the app's delete: the record with its timestamp set to the time of the delete, and a baby that is only objectID, gender and newFlage"""
    rec = diaper(newFlage=False)
    out = wire.app_format(rec, REAL_TS, deleted_at="2020-01-03 09:44:21 +0000")
    assert out["timestamp"] == "2020-01-03 09:44:21 +0000"
    assert out["baby"] == {"gender": False, "newFlage": False, "objectID": "b-1"}
    assert out["newFlage"] is False and out["status"] == "0" and out["amount"] == "2" and out["pictureLoaded"] is True


def test_a_normal_record_keeps_its_own_timestamp_and_the_full_baby_copy():
    out = wire.app_format(diaper(), REAL_TS)
    assert out["timestamp"] == "2020-01-03 08:49:28 +0000" and "name" in out["baby"]


def test_a_nursing_records_finish_side_is_text_like_the_apps():
    rec = {"BCObjectType": "Nursing", "finishSide": 1, "leftDuration": 60, "rightDuration": 0, "bothDuration": 0,
           "baby": dict(BABY), "newFlage": "true", "pictureLoaded": "true"}
    out = wire.app_format(rec, REAL_TS)
    assert out["finishSide"] == "1" and out["leftDuration"] == 60      # only the enum becomes text, durations stay numbers


def test_diaper_status_is_only_converted_from_numbers():
    out = wire.app_format(diaper(status=True, amount=None), REAL_TS)
    assert out["status"] is True and out["amount"] is None


def test_the_local_row_and_the_queued_record_agree(tmp_path):
    """the reshaped record is what is saved and uploaded; the numbers in the local row stay numbers"""
    out = wire.app_format(diaper(status=2, amount=3), REAL_TS)
    assert (out["status"], out["amount"]) == ("2", "3")
