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
mistake to fix, not a real sleep, so it blocks nothing; but a new nap (or start) that begins
inside an open sleep's window (from its start until the next thing logged after it, or now)
is almost certainly that same sleep, so the answer is to END that sleep, never to write a
second one ("open_sleep", decided 2026-12-20). Log anyway is not offered for it.

check() answers one question: may this sleep action be written as asked? It returns
  ok          True when nothing is in the way
  conflicts   the entries in the way, oldest first (each with start/end)
  suggest     a fix that would fit, or None: {"action": "add"|"stop"|"end", "start": s, "end": e}
              ("end" also has object_id: end that open sleep at e instead)
  reason      a short code: ok, before_start, overlaps_sleep, awake_after, awake_during, inside_sleep,
              open_sleep, not_open
The wording for people is made where the baby's name and time zone are known.
"""

AWAKE_TYPES = frozenset({
    "Diaper", "Nursing", "Formula", "Pumped", "OtherFeed",   # changes and feeds (Pumped = a bottle of pumped milk)
    "Medication", "Temperature",                             # you can't give medicine or take a temperature asleep
    "Bath", "Growth", "Vaccine", "DoctorVisit",
})
ACTIONS = ("start", "stop", "add", "restart", "care", "end")


def is_awake(e):
    """Needs the baby awake. A bath is an activity named Bath (the apps have no bath screen), so it counts too."""
    return e["object_type"] in AWAKE_TYPES or (
        e["object_type"] == "OtherActivity" and (e.get("kind") or "").split(" ")[0] == "bath")
MIN_NAP = 60  # seconds: a suggested nap shorter than this is not worth offering


def _end(entry, now):
    return now if entry["end"] is None else entry["end"]


def _sleeps(timeline, exclude=None):
    return [e for e in timeline if e["object_type"] == "Sleep" and e["object_id"] != exclude]


def _awake(timeline):
    return [e for e in timeline if is_awake(e)]


def _result(conflicts, reason, suggest=None):
    conflicts = sorted(conflicts, key=lambda e: (e["start"], e["object_id"]))
    return {"ok": not conflicts, "conflicts": conflicts, "suggest": suggest, "reason": reason if conflicts else "ok"}


def _open_from(timeline, t, now, exclude=None):
    """A sleep left running from t: nothing may overlap or come after it."""
    # a sleep still running goes on past now, so a start at (or after) now is inside it too
    covers = lambda s: s["start"] <= t and (s["end"] is None or t < s["end"])  # noqa: E731
    sleeps = [s for s in _sleeps(timeline, exclude) if _end(s, now) > t or covers(s)]
    awake = [a for a in _awake(timeline) if a["end"] > t]
    if not sleeps and not awake:
        return _result([], "ok")
    inside = any(covers(s) for s in sleeps)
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


def _window_end(timeline, sleep, now):
    """Until when an open sleep could have lasted: the next thing logged after its start, else now."""
    after = [e["start"] for e in timeline
             if e["object_id"] != sleep["object_id"] and e["start"] > sleep["start"]
             and (e["object_type"] == "Sleep" or is_awake(e))]
    return min(after) if after else now


def _open_match(timeline, t, now, running, include_running=True):
    """The open sleep (left open by mistake, or the running one) whose window t falls in, and that window's end."""
    open_ = [e for e in timeline if e.get("unended")]
    if running and include_running:
        open_.append(running)
    hits = []
    for e in open_:
        w = _window_end(timeline, e, now)
        if e["start"] <= t < w:
            hits.append((e, w))
    return max(hits, key=lambda h: h[0]["start"]) if hits else None


def _end_instead(match, until):
    sleep, w = match
    e = min(until, w, sleep["start"] + 86400)   # a sleep lasts at most a day (end_sleep refuses longer)
    suggest = {"action": "end", "object_id": sleep["object_id"], "start": sleep["start"], "end": e} \
        if e - sleep["start"] >= MIN_NAP else None
    return {"ok": False, "conflicts": [{**sleep, "end": None}], "suggest": suggest, "reason": "open_sleep"}


def check(timeline, action, now, start=None, end=None, running=None):
    """
    May this sleep action be written? (see the module docstring for the answer's shape)

    action  start:   a sleep that keeps running, from start
            stop:    the running sleep (running: its timeline entry) ends at end
            add:     a finished nap from start to end
            restart: the running sleep ends at end, and a new one runs from start (start >= end)
            care:    something that needs the baby awake happens at start
            end:     one open sleep (running: its timeline entry, running or left open) ends at end
    """
    if action not in ACTIONS:
        raise ValueError(f"unknown action {action!r}")
    if action == "add" and start is not None and end is not None and end > start:
        match = _open_match(timeline, start, now, running)
        if match:
            return _end_instead(match, end)
    if action == "start" and start is not None:
        match = _open_match(timeline, start, now, running, include_running=False)   # a running one: "Stop sleep" as before
        if match:
            # it is the same sleep: it lasted until the next thing logged (or, with nothing after it, until this start)
            return _end_instead(match, match[1] if match[1] < now else start)
    if action == "end" and not running:
        return {"ok": False, "conflicts": [], "suggest": None, "reason": "not_open"}
    timeline = [e for e in timeline if not e.get("unended")]
    running_id = running["object_id"] if running else None

    if action == "start":
        return _open_from(timeline, start, now)

    if action == "add":
        if end is None or start is None or end <= start:
            return {"ok": False, "conflicts": [], "suggest": None, "reason": "before_start"}
        return _closed(timeline, start, end, now)

    if action in ("stop", "restart", "end"):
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
            if suggest and action == "end":
                suggest = {**suggest, "action": "end", "object_id": running_id}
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
    if reason == "not_open":
        return "That sleep has already ended (or is not there any more)."
    if reason == "open_sleep":
        sleep = conflicts[0]
        is_running = running and sleep["object_id"] == running["object_id"]
        text = (f"{name} has been asleep since {clock(sleep['start'])}." if is_running
                else f"{name} has a sleep from {clock(sleep['start'])} that was never ended.")
        if suggest:
            return text + f" End that sleep at {clock(suggest['end'])} instead?"
        return text + f" End that sleep first: pick when {name} woke up."
    if reason == "before_start":
        if action in ("stop", "restart", "end") and running:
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
    elif suggest and suggest["action"] in ("stop", "end"):
        text += f" Did {name} wake up at {clock(suggest['end'])}?"
    else:
        text += " Pick another time."
    return text
