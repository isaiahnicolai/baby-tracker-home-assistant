"""
Sleep blockers: does a sleep's start or end fit around what else was logged?

A baby cannot be asleep across another sleep, or across anything that needs the baby awake
(a diaper change, a feed, nursing, a supplement, medicine, a temperature, a bath, a growth
check, a vaccine, a doctor visit). Pumping is the parent's, so it never blocks; nor do notes,
milestones, joys and other activities (a car ride can be slept through).

Everything here is plain Python over plain values, so it can be tested on its own:
times are POSIX seconds, and each entry of the timeline is a dict with
  object_type, object_id, kind (a short label such as "wet diaper"),
  start (seconds) and end (seconds, or None for a sleep that has not ended).
A point entry (a diaper) has end == start; nursing and sleeps span their duration.
An entry with unended=True (a sleep left open long ago, or behind a later sleep) is a
mistake to fix, not a real sleep, so it blocks nothing.

check() answers one question: may this sleep action be written as asked? It returns
  ok          True when nothing is in the way
  conflicts   the entries in the way, oldest first (each with start/end)
  suggest     a fix that would fit, or None: {"action": "add"|"stop", "start": s, "end": e}
  reason      a short code: ok, before_start, overlaps_sleep, awake_after, awake_during, inside_sleep
The wording for people is made where the baby's name and time zone are known.
"""

AWAKE_TYPES = frozenset({
    "Diaper", "Nursing", "Formula", "Pumped", "OtherFeed",   # changes and feeds (Pumped = a bottle of pumped milk)
    "Medication", "Temperature",                             # you can't give medicine or take a temperature asleep
    "Bath", "Growth", "Vaccine", "DoctorVisit",
})
ACTIONS = ("start", "stop", "add", "restart", "care")
MIN_NAP = 60  # seconds: a suggested nap shorter than this is not worth offering


def _end(entry, now):
    return now if entry["end"] is None else entry["end"]


def _sleeps(timeline, exclude=None):
    return [e for e in timeline if e["object_type"] == "Sleep" and e["object_id"] != exclude]


def _awake(timeline):
    return [e for e in timeline if e["object_type"] in AWAKE_TYPES]


def _result(conflicts, reason, suggest=None):
    conflicts = sorted(conflicts, key=lambda e: (e["start"], e["object_id"]))
    return {"ok": not conflicts, "conflicts": conflicts, "suggest": suggest, "reason": reason if conflicts else "ok"}


def _open_from(timeline, t, now, exclude=None):
    """A sleep left running from t: nothing may overlap or come after it."""
    sleeps = [s for s in _sleeps(timeline, exclude) if _end(s, now) > t]
    awake = [a for a in _awake(timeline) if a["end"] > t]
    if not sleeps and not awake:
        return _result([], "ok")
    inside = any(s["start"] <= t < _end(s, now) for s in sleeps)
    if inside:
        return _result(sleeps + awake, "inside_sleep")
    # the first thing after t ends the nap that really happened
    first = min(e["start"] for e in sleeps + awake)
    suggest = {"action": "add", "start": t, "end": first} if first - t >= MIN_NAP else None
    return _result(sleeps + awake, "overlaps_sleep" if sleeps and min(s["start"] for s in sleeps) == first else "awake_after", suggest)


def _closed(timeline, s, e, now, exclude=None):
    """A sleep from s to e: nothing may overlap it."""
    sleeps = [x for x in _sleeps(timeline, exclude) if x["start"] < e and _end(x, now) > s]
    awake = [a for a in _awake(timeline) if a["start"] < e and a["end"] > s]
    if not sleeps and not awake:
        return _result([], "ok")
    if any(x["start"] <= s < _end(x, now) for x in sleeps):
        return _result(sleeps + awake, "inside_sleep")
    first = min(x["start"] for x in sleeps + awake)
    suggest = {"action": "add", "start": s, "end": first} if first > s and first - s >= MIN_NAP else None
    return _result(sleeps + awake, "overlaps_sleep" if sleeps and min(x["start"] for x in sleeps) == first else "awake_during", suggest)


def check(timeline, action, now, start=None, end=None, running=None):
    """
    May this sleep action be written? (see the module docstring for the answer's shape)

    action  start:   a sleep that keeps running, from start
            stop:    the running sleep (running: its timeline entry) ends at end
            add:     a finished nap from start to end
            restart: the running sleep ends at end, and a new one runs from start (start >= end)
            care:    something that needs the baby awake happens at start
    """
    if action not in ACTIONS:
        raise ValueError(f"unknown action {action!r}")
    timeline = [e for e in timeline if not e.get("unended")]
    running_id = running["object_id"] if running else None

    if action == "start":
        return _open_from(timeline, start, now)

    if action == "add":
        if end is None or start is None or end <= start:
            return {"ok": False, "conflicts": [], "suggest": None, "reason": "before_start"}
        return _closed(timeline, start, end, now)

    if action in ("stop", "restart"):
        if not running:
            return {"ok": False, "conflicts": [], "suggest": None, "reason": "not_running"}
        s = running["start"]
        if end is None or end <= s:
            return {"ok": False, "conflicts": [], "suggest": None, "reason": "before_start"}
        # anything awake between the sleep's start and the chosen end means the baby woke earlier
        between = [a for a in _awake(timeline) if a["start"] < end and a["end"] > s]
        others = [x for x in _sleeps(timeline, running_id) if x["start"] < end and _end(x, now) > s]
        if between or others:
            first = min(x["start"] for x in between + others)
            suggest = {"action": "stop", "start": s, "end": first} if first > s else None
            return _result(between + others, "awake_during", suggest)
        if action == "restart":
            if start is None or start < end:
                return {"ok": False, "conflicts": [], "suggest": None, "reason": "before_start"}
            after = _open_from([e for e in timeline if e["object_id"] != running_id], start, now)
            return after
        return _result([], "ok")

    # care: an awake entry at start. Inside a finished nap it clashes; during a running sleep it means the baby woke up.
    t = start
    inside = [x for x in _sleeps(timeline) if x["end"] is not None and x["start"] < t < x["end"]]
    if inside:
        return _result(inside, "inside_sleep")
    if running and running["start"] < t:
        return {"ok": False, "conflicts": [running], "suggest": {"action": "stop", "start": running["start"], "end": t},
                "reason": "sleep_running"}
    return _result([], "ok")


def what(entry):
    """A record in a sentence: 'a wet diaper', 'a nap', 'nursing'."""
    kind, object_type = entry.get("kind") or "", entry["object_type"]
    if object_type == "Sleep":
        return "a nap"
    if object_type in ("Nursing", "Medication"):
        return kind or object_type.lower()
    if object_type == "Temperature":
        return "a temperature check"
    if object_type in ("Formula", "Pumped", "OtherFeed"):
        return f"a feed ({kind})" if kind else "a feed"
    return f"{'an' if kind[:1].lower() in 'aeiou' else 'a'} {kind}" if kind else "an entry"

def message(name, action, result, start, running, clock):
    """What check says, in plain words for people (a suggestion ends with a question). clock(ts) -> "6:26 AM"."""
    reason, conflicts, suggest = result["reason"], result["conflicts"], result["suggest"]
    if reason == "ok":
        return ""
    if reason == "not_running":
        return f"{name} is not asleep, so there is no sleep to stop."
    if reason == "before_start":
        if action in ("stop", "restart") and running:
            return f"That is before the sleep started ({clock(running['start'])}). Pick a later wake-up time."
        return "The wake-up time must be after the fall-asleep time."
    first = conflicts[0]
    when = first["start"]
    if reason == "sleep_running":
        return f"{name} has been asleep since {clock(running['start'])}. Did {name} wake up at {clock(suggest['end'])}?"
    if reason == "inside_sleep":
        nap = next((c for c in conflicts if c["object_type"] == "Sleep" and c["start"] <= (start or 0)), first)
        if nap["end"] is None or (running and nap["object_id"] == running["object_id"]):
            return f"{name} has been asleep since {clock(nap['start'])}. Choose \"Stop sleep\" or \"Start a new nap\"."
        return f"{clock(start)} is inside {name}'s nap from {clock(nap['start'])} to {clock(nap['end'])}. Pick another time."
    text = f"{name} had {what(first)} at {clock(when)}"
    if reason == "overlaps_sleep":
        text = f"{name} already has a nap from {clock(first['start'])} to {clock(first['end'] if first['end'] is not None else when)}"
    if action in ("start", "restart") and reason in ("awake_after", "overlaps_sleep"):
        text += f", after {clock(start)}"
    else:
        text += ", during this nap"
    more = len(conflicts) - 1
    if more:
        text += f" (and {more} more {'entry' if more == 1 else 'entries'})"
    text += "."
    if suggest and suggest["action"] == "add":
        text += f" Was this a nap from {clock(suggest['start'])} to {clock(suggest['end'])}?"
    elif suggest and suggest["action"] == "stop":
        text += f" Did {name} wake up at {clock(suggest['end'])}?"
    else:
        text += " Pick another time."
    return text
