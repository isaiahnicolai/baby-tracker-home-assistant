<p align="center">
  <img src="https://raw.githubusercontent.com/isaiahnicolai/baby-tracker-home-assistant/main/custom_components/baby_tracker/brand/icon.png" alt="Baby Tracker icon" width="128">
</p>

# Baby Tracker for Home Assistant

A custom integration for the [Baby Tracker](https://apps.apple.com/us/app/baby-tracker-newborn-log/id779656557)
app by [Nighp](https://nighp.com). Home Assistant signs in to your account's sync service, shows
each baby's diapers, feeds, sleep, growth and health, works out what's due next, and logs new
records from buttons, switches, actions and voice.

This integration is not made or supported by Nighp, the maker of Baby Tracker. For help, open an
issue in this repository; please don't contact Nighp.

Version 2 is built on Will Adler's [ha-baby-tracker](https://github.com/wtadler/ha-baby-tracker)
integration and his [pybabytracker](https://github.com/wtadler/pybabytracker) library, with the
sensors, alerts, insights, controls and voice commands of version 1 added on top. Upgrading from 1.x
keeps every entity ID: see [Upgrading from 1.x](#upgrading-from-1x).

## What you get

Each baby in the account becomes a device. From Will's integration:

| Entity | What it shows or does |
|---|---|
| **Last diaper**, **Last feed**, **Last sleep** | When it happened, with the details (type, amount, sides, note) as attributes. The newest of nursing, formula, and pumped milk is the last feed. |
| **Last nursing**, **Last sleep duration** | When the newest nursing happened, even if a bottle came after it, and how many minutes the newest finished sleep lasted. |
| **Asleep** | On while the baby's newest sleep is running, started from any device. |
| **Diapers today**, **Feeds today**, **Bottle volume today**, **Nursing minutes today** | Counts and minutes since local midnight. They chart and keep long-term statistics. |
| **Wet diaper**, **Dirty diaper**, **Mixed diaper**, **Bottle** buttons | Log that record now. The bottle is the one set by **Bottle size** and **Bottle type**. |
| **Sleep**, **Nursing left**, **Nursing right** switches | Start and stop timers. See [Timers](#timers). |
| **Nursing left time**, **Nursing right time**, **Discard nursing** | The running nursing session's minutes per side, and a way to drop it. |
| **Photo** | The baby's photo in the app. It is downloaded the first time something asks to show it. |
| **Last medicine**, **Next medicine dose** | The newest dose, and when its medicine can be given again (the `medicines` attribute has each medicine's own next time). |
| **Last** *activity*, such as **Last Tummy Time** | One for each activity type the baby has been logged with. |
| **Last temperature**, **Weight**, **Length**, **Head circumference** | The newest reading of each, shown in your unit system's units. |
| **Sleep timer**, **Nursing timer** | When the running timer started, for a [live activity](#live-activity-on-your-iphone). |

Added on top, as version 1 had them:

| Entity | What it shows or does |
|---|---|
| **Next feeding**, **Time since last feeding**, **Feed interval**, **Next feed** | When the next feed is due, from the baby's age and recent feeds. **Time since last feeding** has a `friendly_time` attribute ("2 h 10 min"). |
| **Next sleep**, **Expected wake**, **Wake window** | When the baby is likely to get tired, or to wake from the running sleep. |
| **Intake 24h**, **Intake status**, **Diaper adequacy** | Milk in the last 24 hours against what's expected for the baby's weight and age, and whether wet and dirty diapers are on track. |
| **Weight percentile**, **Length percentile**, **Head percentile**, **Weight gain**, **Corrected age** | WHO growth percentiles and weight velocity. |
| **Daily summary** | Today's bottle volume, nursing minutes, diapers and hours of sleep, as attributes. |
| **Feedings**, **Diapers**, **Wet diapers**, **Poopy diapers**, **Nursing minutes**, **Bottle volume** | Totals over the last 7 days, with per-day averages in the attributes. |
| **Last wet diaper**, **Last dirty diaper**, **Bath**, **Last milestone**, **Last vaccine**, **Last doctor visit**, **Last activity**, **Recent entries** | The newest of each, and the last 10 records. |
| **Average bedtime**, **Which breast next**, **Upcoming milestones**, **Upcoming vaccines**, **Pump summary**, **Info** | Sleep pattern, the side to offer next, what's coming up by age, and the baby's details. |
| **Feeding overdue**, **No poop**, **Low wet diapers**, **Fever**, **Long sleep**, **Intake low**, **Feed due**, **Wake to feed**, **Sleep due**, **Nap running long** | Alerts. See [Alerts](#alerts). |
| **Night mode**, **Nursing**, **Sleep source** | On between the night hours, while a nursing timer runs, and while the [sleep source](#sleep-from-an-owlet-snoo-or-another-entity) says the baby is asleep. |
| **Start sleep**, **End sleep**, **Start nursing left**, **Start nursing right**, **End nursing**, **Give medicine**, **Log tummy time**, **Log bath**, **Undo last entry** buttons | One-press logging. **Give medicine** logs the **Medicine** select's medicine at **Medicine amount**; **Log tummy time** logs **Tummy time minutes**. |
| **Bottle size**, **Medicine amount**, **Tummy time minutes** numbers, **Bottle type**, **Medicine** selects | What the buttons log. **Bottle size** and **Bottle type** change what the **Bottle** button logs. |
| **Calendar** | The baby's feeds, sleeps, baths, doctor visits and medicines. A sleep lasts as long as it did; everything else is a 15-minute event. |
| **Activity** event | Fires `feeding`, `diaper`, `sleep_start`, `sleep_end`, `bath`, `medicine`, `photo` or `undo` when a sync brings something new, with the record's details as attributes. |
| **Photo landscape**, **Latest photo** | The photo's wide crop, and the newest photo attached to any of the baby's records, with what it's attached to as attributes. |

Each account becomes a device with **Last pump**, a **Pump timer** switch and sensor, and **Last
breast** (the side the newest nursing or pump started on), plus **Babies asleep**, **Feeds today**,
**Last fed baby**, **Pumped milk inventory**, **Next feed due**, **Next feed baby**, and the **Sync
now** and **Force resync** buttons. Babies added to the account later show up without a restart.

Every entity is on from the start.

## Installation

It needs Home Assistant 2026.10.0 or later. Install it with HACS as a custom repository:

1. In HACS, open the ⋮ menu and choose **Custom repositories**.
2. Add `https://github.com/isaiahnicolai/baby-tracker-home-assistant` with the type
   **Integration**.
3. Search for **Baby Tracker**, download it, and restart Home Assistant.

The button opens its page in HACS for you:

[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=isaiahnicolai&repository=baby-tracker-home-assistant&category=integration)

Home Assistant installs the `pybabytracker` library when it loads the integration. Without HACS,
copy `custom_components/baby_tracker` into `<config>/custom_components/` and restart.

This integration and Will's use the same domain, `baby_tracker`, so only one of them can be
installed at a time.

## Configuration

[![Open your Home Assistant instance and start setting up a new integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=baby_tracker)

1. Go to **Settings > Devices & services > Add integration** and choose **Baby Tracker**.
2. Enter the email and password you use in the app.

Home Assistant loads the account's history once, then checks for new records every 5 minutes.
Records it writes itself show at once. It signs in as its own device, named "Home Assistant",
which appears in the app's device list after its first record. If the password changes, Home
Assistant asks you to sign in again.

**Options** (the integration's **Configure** button):

- **Bottle size**, **Bottle unit** and **Bottle type**: what each **Bottle** button logs. The
  default is 4 fl. oz. of formula, or 120 mL in a metric unit system.
- **Feeding overdue after**, **Wet diapers expected per day**, **Fever temperature**: alert
  thresholds. **Feeding overdue after** at 0 follows the baby's age.
- **Night starts at** and **Night ends at**: the hours **Night mode** is on.
- **Set each baby's sleep source and tracked activities next**: opens a step for each baby.

### Sleep from an Owlet, Snoo or another entity

In a baby's options step, pick an **Entity** and the **States that mean asleep** (by default `on`,
`asleep` and `sleeping`). Once the entity has shown an asleep state for the minimum length (5
minutes by default), a sleep starts in Baby Tracker, back-dated to when it fell asleep. It ends
when the entity has been out of the asleep states for longer than the gap (10 minutes by default),
at the moment it left them; a shorter wake is the same sleep. **Sleep source** shows whether the
entity says asleep now.

### Tracked activities

Alerts only fire for what a baby is logged for. By default a group (feeds, diapers, sleep,
medicine, growth, temperature) counts as tracked when the baby has a record of it from the last two
weeks, and a baby younger than two weeks tracks everything, so a family that stopped logging
diapers doesn't get diaper alerts. **Tracked activities** sets the list by hand.

## Timers

- **Sleep** is on while the baby's newest sleep is running, wherever it started. Turn it on to
  start a sleep and off to end it, even one a phone started. **Start sleep** and **End sleep** do
  the same as buttons, for automations that press them.
- **Nursing left** and **Nursing right** work like the app's side buttons. Turn a side on to
  start, turn the other side on to switch, and turn the lit side off to stop and log the session.
  The app doesn't sync a running nursing timer, so these show only Home Assistant's own timer.
- **Pump timer** works the same way for the account. To save an amount when stopping, call
  `baby_tracker.stop_pump` with `amount`.

Nursing and pump timers survive a restart. One left running for over an hour raises a repair.

## Alerts

Each alert is a problem binary sensor with its `threshold`, `current_value` and a `reason` as
attributes:

| Alert | On when |
|---|---|
| **Feeding overdue** | The last feed is older than the interval for the baby's age (3.5 hours in the first month, up to 6 hours after 6 months) or your setting. |
| **No poop** | No dirty or mixed diaper for 24 hours (48 after 6 weeks, 72 after 6 months). |
| **Low wet diapers** | From 8 p.m., fewer wet or mixed diapers today than the expected number (4 by default), for a baby over 3 days old. |
| **Fever** | A temperature from the last day was at or above the fever temperature. |
| **Long sleep** | One sleep has run for 4 hours in the first month (6, 8 and 12 hours as the baby grows). |
| **Intake low** | Bottle milk in the last 24 hours is under the range for the baby's weight. |
| **Feed due** | The predicted time of the next feed has passed. |
| **Wake to feed** | The longest sensible gap between feeds for the baby's age has passed. |
| **Sleep due** | An awake baby has reached the end of the usual wake window. |
| **Nap running long** | A sleep has run 30 minutes past its expected wake. |

Turn an alert off for the current episode with `baby_tracker.dismiss_alert`, or all of them with
`baby_tracker.dismiss_all_alerts`. A dismissed alert comes back once its condition has cleared and
happens again.

## Actions

A baby's actions take the baby's device as `device_id`. The account's actions take
`config_entry_id`, and `undo` takes either. **Developer tools > Actions** shows every field.

| Action | What it does |
|---|---|
| `baby_tracker.log_diaper` | Log a wet, dirty, or mixed diaper. |
| `baby_tracker.log_bottle` | Log a formula or pumped-milk bottle. |
| `baby_tracker.log_nursing` | Log a finished nursing session by side. |
| `baby_tracker.log_sleep` | Log a finished sleep. |
| `baby_tracker.start_sleep`, `baby_tracker.stop_sleep` | Start or end the baby's sleep. |
| `baby_tracker.start_nursing`, `baby_tracker.switch_nursing_side`, `baby_tracker.stop_nursing`, `baby_tracker.discard_nursing` | Run Home Assistant's nursing timer. |
| `baby_tracker.log_pump`, `baby_tracker.start_pump`, `baby_tracker.stop_pump` | Log a pump on the account, or run its timer. |
| `baby_tracker.log_medicine` | Log a dose of a medicine on the account's list (by name or ID); the amount defaults to its usual dose. |
| `baby_tracker.add_medicine` | Add a medicine to the account's list, with its unit, usual dose and interval. |
| `baby_tracker.log_temperature` | Log a temperature in °F or °C. A reading no body could have is refused. |
| `baby_tracker.log_activity` | Log an activity of a type the account has, such as Tummy Time. |
| `baby_tracker.log_bath` | Log a bath (an activity named Bath, which it adds to the account if missing). |
| `baby_tracker.log_solids` | Log a solid food; a food not on the account's list is added first. |
| `baby_tracker.add_food` | Add a food to the account's list. |
| `baby_tracker.log_growth` | Log a weight, length and head circumference (any of them). |
| `baby_tracker.log_milestone`, `baby_tracker.log_vaccine` | Log a milestone or vaccine by name; a new name is added to the list first. |
| `baby_tracker.log_joy` | Log a joy (a moment worth keeping) with a note. |
| `baby_tracker.undo` | Delete the newest record Home Assistant wrote, or one by `object_id`. |
| `baby_tracker.delete_record` | Delete any record by `object_id`, wherever it was logged. |
| `baby_tracker.list_babies` | Return each baby's name, ID and device ID (a response-only action). |
| `baby_tracker.sync`, `baby_tracker.force_resync` | Check for new records now, or reload the account's history from the start. |
| `baby_tracker.dismiss_alert`, `baby_tracker.dismiss_all_alerts` | Turn alerts off until their condition clears. |

Times default to now, except for `log_sleep`, which needs a start and an end. The `log_*` actions
and `start_sleep` take an optional `object_id`; reuse it to retry a write safely, and the record is
added once.

## Voice control (Assist)

The integration answers Assist questions and commands such as "log a wet diaper for Ava", "Ava had
4 ounces of formula", "start sleep for Ava", "when did Ava last eat", "when is Ava's next feed",
"how much has Ava eaten today", "is Ava asleep" and "how is Ava doing". Assist needs the sentences
in `<config>/custom_sentences/en/baby_tracker.yaml`, with your babies' names in them: a repair
offers to write the file, and offers again when a baby is added or renamed.

## Live activity on your iPhone

The blueprint `blueprints/automation/baby_tracker/live_activity.yaml` shows a running sleep or
nursing timer as an iOS Live Activity through the Home Assistant Companion app. Import it from
**Settings > Automations & scenes > Blueprints > Import blueprint** with
`https://github.com/isaiahnicolai/baby-tracker-home-assistant/blob/main/blueprints/automation/baby_tracker/live_activity.yaml`,
then create one automation per baby and phone with that baby's **Sleep timer** and **Nursing
timer** sensors and the phone's `notify.mobile_app_…` action. It needs iOS 17.2 or later.

The same folder has blueprints for a feed-due, sleep-due and wake-to-feed notification, a daily
low-intake check, and a notification with each new photo.

## Use cases

**Log sleep from a smart sock or bassinet.** Set the baby's [sleep source](#sleep-from-an-owlet-snoo-or-another-entity),
or have an automation press **Start sleep** and **End sleep**.

**A crib-side button.** Map a physical button to `button.press` on **Wet diaper** or **Bottle**.
One press logs the record, and **Undo last entry** fixes a mistaken one.

**A feeding reminder.** Notify when **Next feeding** is under 15 minutes and **Nursing** is off.

**Quiet the house while the baby sleeps.**

```yaml
automation:
  - alias: Quiet mode while the baby sleeps
    triggers:
      - trigger: state
        entity_id: binary_sensor.baby_asleep
        to: ["on", "off"]
    actions:
      - action: "input_boolean.turn_{{ trigger.to_state.state }}"
        target:
          entity_id: input_boolean.quiet_mode
```

**React to anything new.** Trigger on the baby's **Activity** event entity and check
`trigger.to_state.attributes.event_type`.

## Upgrading from 1.x

Installing 2.0 over 1.x migrates the config entry at the next start. Every entity keeps its entity
ID, name, area and history, and the "Home Assistant" device in the app stays the same device. The
1.x SQLite copy of the account (`baby_tracker.db`) is deleted: 2.0 keeps the account in memory and
in Home Assistant's own storage.

What changes:

- **Last diaper**, **Last feeding** and **Last sleep** now have the time as their state, with the
  details as attributes. The 1.x **Last diaper time**, **Last feeding time** and **Last sleep time**
  sensors, which repeated that time, are removed, as are **Pending uploads**, the fixed 3 to 8 oz
  bottle buttons and the Tylenol button (use **Bottle** with **Bottle size**, and **Give
  medicine**).
- **Last pump** belongs to the account, not to each baby.
- The `babytracker` command line tool and the `babytracker_client` Python package are gone; use
  [pybabytracker](https://github.com/wtadler/pybabytracker).
- Actions take the baby's device (`device_id`) instead of `baby_name`, and several were renamed:

| 1.x action | 2.0 action |
|---|---|
| `add_diaper` | `log_diaper` (wet, dirty or mixed; dry is gone) |
| `add_nursing` | `log_nursing` |
| `add_formula`, `add_pumped`, `add_small_bottle` and the other bottle sizes | `log_bottle` with `kind` and `amount` |
| `add_temperature` | `log_temperature` |
| `add_solids` | `log_solids` |
| `create_medicine`, `create_food` | `add_medicine`, `add_food` |
| `undo_last` | `undo` |
| `log_doctor_visit`, `attach_photo` | Removed; log these in the app |

`log_bath`, `log_pump`, `log_medicine`, `log_growth`, `log_milestone`, `log_vaccine`, `log_sleep`,
`log_activity`, `log_joy`, `delete_record`, `list_babies`, `sync`, `force_resync`,
`dismiss_alert` and `dismiss_all_alerts` keep their names. Scripts and automations that call a
renamed action, or pass `baby_name`, need updating.

## Known limitations

- **Records arrive every 5 minutes.** Press **Sync now** or call `baby_tracker.sync` to check
  sooner.
- **A nursing timer running on a phone isn't visible** until it stops, because the app doesn't sync
  it.
- **The service has no public API.** The library speaks the app's own sync protocol, worked out
  from observed traffic. Nighp can change it without notice.
- **Undo only removes Home Assistant's own records.** `delete_record` can delete any record.
- **Doctor visits and photos can't be added** from Home Assistant; log them in the app.
- **Predictions are estimates** from the baby's age and recent records, not medical advice.
- **A sleep is at most 24 hours,** and nursing and pump sides at most 240 minutes.

## Troubleshooting

**A sensor looks stale or unavailable.** Phone records arrive within 5 minutes. If the sensors are
unavailable, the sync is failing; the Home Assistant log has the error.

**A repair says a timer has run for over an hour.** It was probably forgotten. Turn off its switch
to save it, or press **Discard nursing** to drop a nursing one.

**A repair says Baby Tracker can't write for your account.** Writing is paused so nothing is
skipped or overwritten. Delete the account's entry under **Settings > Devices & services** and add
it again with the same email and password.

**A repair says the sync group changed.** Sync was reset in the Baby Tracker app. Fix the repair
under **Settings > Repairs**: it joins the account again as a new device and loads the new group
from the start. Nothing is lost from the account, and the babies' devices and entities stay as
they were.

**Assist doesn't understand a baby's name.** Fix the voice commands repair, which rewrites the
sentence file with the current names, then restart Home Assistant.

**Reporting a bug:** on the integration's page, choose **Download diagnostics** and attach it to an
[issue](https://github.com/isaiahnicolai/baby-tracker-home-assistant/issues). It redacts the email,
password, and device ID, and holds no baby's name and no notes.

## Removing a baby

A baby deleted in the app is removed from Home Assistant at the next sync, with its device and
entities.

## Removal

1. Under **Settings > Devices & services**, open **Baby Tracker** and choose **Delete**.
2. Delete `custom_components/baby_tracker` and restart Home Assistant.
3. Delete `<config>/custom_sentences/en/baby_tracker.yaml` if the voice commands repair wrote it.

The "Home Assistant" device stays in the app's device list.

## Credits

Built on Will Adler's [ha-baby-tracker](https://github.com/wtadler/ha-baby-tracker) and
[pybabytracker](https://github.com/wtadler/pybabytracker).

## License

MIT. See [LICENSE](LICENSE).
