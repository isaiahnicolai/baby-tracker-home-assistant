"""Make a record look the way the Android app itself writes it, before it is saved and uploaded.

The integration used to send a few things differently from the app: yes/no flags as the text "true" (the app sends a real true),
a diaper's status and amount and a nursing record's finishSide as numbers (the app sends text), unset diaper fields the app leaves out, an extra object type inside a
milk amount, and a copy of the baby with a 1970 timestamp and a few extra or missing keys. Older apps and phones accepted that.
A newer phone may not, so the records are brought into the app's own shape here, in one place.

Only what has been seen in records written by the app is changed. Free text is never touched.
"""

from __future__ import annotations

import copy
from typing import Any, Dict, Optional

# yes/no flags: the app writes real booleans. (Never convert free text such as a note that happens to say "true".)
_FLAGS = ("pictureLoaded", "newFlage", "englishMeasure")
# a diaper's optional details; 5 means "not set" and the app leaves them out
_DIAPER_UNSET = {"peeColor": 5, "pooColor": 5, "texture": 5}


def _flags(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: (_bool(v) if k in _FLAGS else _flags(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [_flags(v) for v in value]
    return value


def _bool(value: Any) -> Any:
    if value == "true":
        return True
    if value == "false":
        return False
    return value


def app_format(record: Dict[str, Any], baby_timestamp: Optional[str] = None, deleted_at: Optional[str] = None) -> Dict[str, Any]:
    """The record in the shape the app writes it. `baby_timestamp` is the real timestamp of the baby this record belongs to.
    For a delete pass `deleted_at` (the time of the delete): the app sends the record with that timestamp and only the baby's
    objectID, gender and newFlage."""
    rec = _flags(copy.deepcopy(record))
    kind = rec.get("BCObjectType")

    # the baby copy inside the record: the app sends dob, gender, name, pictureName, objectID, timestamp and newFlage (false)
    baby = rec.get("baby")
    if isinstance(baby, dict) and kind != "Baby":
        baby.pop("BCObjectType", None)
        if not baby.get("dueDay"):
            baby.pop("dueDay", None)
        baby["newFlage"] = False
        if baby_timestamp:
            baby["timestamp"] = baby_timestamp

    # a milk amount is {englishMeasure, value}: the app has no object type in it
    amount = rec.get("amount")
    if isinstance(amount, dict) and kind in ("Formula", "Pumped"):
        amount.pop("BCObjectType", None)

    if deleted_at:
        rec["timestamp"] = deleted_at
        if isinstance(baby, dict) and kind != "Baby":
            rec["baby"] = {"gender": bool(baby.get("gender", False)), "newFlage": False, "objectID": baby.get("objectID")}

    if kind == "Diaper":
        for key, unset in _DIAPER_UNSET.items():
            if rec.get(key) in (unset, str(unset)):
                rec.pop(key, None)
        if not rec.get("flag"):
            rec.pop("flag", None)
        for key in ("status", "amount"):
            if isinstance(rec.get(key), (int, float)) and not isinstance(rec[key], bool):
                rec[key] = str(int(rec[key]))
    if kind == "Nursing" and isinstance(rec.get("finishSide"), (int, float)) and not isinstance(rec["finishSide"], bool):
        rec["finishSide"] = str(int(rec["finishSide"]))      # the app sends which side finished as text
    return rec
