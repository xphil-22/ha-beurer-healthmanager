# beurer HealthManager Pro for Home Assistant

[![HACS Default](https://img.shields.io/badge/HACS-Default-41BDF5.svg)](https://hacs.xyz/)
[![GitHub release](https://img.shields.io/github/v/release/xphil-22/ha-beurer-healthmanager)](https://github.com/xphil-22/ha-beurer-healthmanager/releases)
[![Validate](https://github.com/xphil-22/ha-beurer-healthmanager/actions/workflows/validate.yml/badge.svg)](https://github.com/xphil-22/ha-beurer-healthmanager/actions/workflows/validate.yml)

Unofficial integration that brings your measurements from the **beurer HealthManager Pro** cloud
into Home Assistant (cloud polling every 15 minutes). It works with every beurer device whose
measurements end up in the HealthManager Pro app (Bluetooth, Wi‑Fi or "Scan & Save").
The app keeps working as usual.

![Dashboard with weight history, blood pressure and body composition (demo data)](docs/dashboard.png)

*Example dashboard built from the sensors of this integration (demo data).*

![Scale dashboard with body composition, records and 12-month history (demo data)](docs/scale.png)

*Scale view with body composition, yearly records and 12-month history (demo data).*

> [!IMPORTANT]
> This project is **not affiliated with, endorsed or supported by Beurer GmbH**. "beurer" and
> "HealthManager Pro" are trademarks of Beurer GmbH and are used only to describe compatibility.
> It uses the same (undocumented) cloud interface as the app, which may change at any time.
> **This is not a medical device.** Do not use it for diagnosis or treatment decisions.

## Features

| Category | Status | Entities |
|---|---|---|
| Scale / body analysis | ✅ tested | Weight, BMI, body fat, body water, muscle, bone mass, BMR, AMR, last weighing, **weight change 7 / 30 days**, **7-day average**, **trend (kg/week)**, **days since last weighing**, **weight to goal** (if a goal is set); optional (disabled by default): soft lean mass, lean body mass, protein mass, subcutaneous fat, ideal weight |
| Blood pressure | 🧪 experimental | One sensor per value (systolic, diastolic, pulse, …), **7-day averages** (all, morning, evening), **ESH blood pressure category**, **pulse pressure**, days since last measurement |
| Blood glucose, pulse oximeter, temperature, ECG, activity, activity pulse, sleep, water intake | 🧪 experimental | Created automatically from the data: one sensor per numeric value plus a "last entry" timestamp and "days since last entry" |
| Medication, medicines, diary (comments) | 🧪 experimental | "Last entry" timestamp with the entry as attributes; number of configured medicines |
| Multiple users per scale | ✅ | One integration entry per HealthManager Pro account, see below |
| **Complete measurement history** | ✅ tested | All past measurements are imported into the long-term statistics, see below |

- Every sensor shows the **last known value** – a weight-only measurement does not reset body fat etc. to "unknown".
- **Refresh button** to fetch new measurements immediately; polling interval configurable (5–240 min,
  default 15) under *Configure*.
- Event `beurer_healthmanager_new_measurement` is fired for every new entry (all categories), e.g. for
  automations. Event data: `entry_id`, `category`, `measured_at`, `data`, `previous`
  (the entry before, e.g. to calculate the change).
- Action `beurer_healthmanager.get_measurements` returns stored measurements as response data, see below.
- Re-authentication flow when the password changes, diagnostics download.
- **Repairs**: a notice under *Settings → Repairs* when the beurer cloud has been unreachable for more
  than 6 hours or suddenly answers in an unknown format.

### Which scales?

Every beurer scale that transfers its measurements to the **HealthManager Pro** app – the integration
reads the cloud, so the model does not matter. According to beurer's product pages and catalogues,
these scales work with the app, for example:

- BF 500, BF 600 Pure
- BF 880 WiFi, BF 980 WiFi
- BF 915 Signature Line
- BF 990, BF 1000
- BF 105 Body Complete

The BF 880 has been confirmed by a user. The list is not complete: if your scale shows up in the
HealthManager Pro app, its values arrive in Home Assistant. The same applies to blood pressure monitors
and the other beurer devices of the app.

### Measurement history

Home Assistant normally records a value when it is *polled*, not when it was *measured*, and knows
nothing about measurements from before the installation. This integration therefore writes every
measurement – including the complete history of your account – **with its real timestamp** into the
long-term statistics of the sensors. Use a *Statistics graph* card to see e.g. your weight over years.

- The first import happens about **one hour after setup** (the statistic has to be created by the
  recorder first); afterwards new measurements are added on every poll once their hour is complete.
- Measurements that reach the cloud late (e.g. offline weighings synced later) land at the correct time.
- The normal state history (*History* panel) still shows when a value arrived in Home Assistant.

### Derived values

- *Weight change 7/30 days*: latest weighing minus your weight N days earlier. If you did not weigh
  yourself exactly on that day, the reference weight is interpolated between the surrounding weighings.
- *Weight 7-day average*: mean of all weighings in the 7 days up to the latest one; smooths out
  day-to-day water fluctuations.
- *Weight trend*: slope of a linear regression over the weighings of the 30 days up to the latest
  one, in kg per week (negative = losing). Needs at least three weighings spanning a week.
- *Weight to goal*: latest weight minus the goal weight set under *Configure* (positive = still to lose).
  Only created when a goal is set.
- *Systolic/Diastolic 7-day average*: mean of all measurements of the last 7 days. The *morning*
  (04:00–11:59) and *evening* (17:00–03:59) variants only count measurements of that time of day,
  as recommended by the ESH for home blood pressure monitoring.
- *Pulse pressure*: systolic minus diastolic of the latest measurement.
- *Days since last entry*: whole days since the newest entry of a category, e.g. for reminders.
- *Blood pressure category*: classification of the latest measurement according to the
  [ESH 2023 guideline](https://doi.org/10.1097/HJH.0000000000003480) (optimal, normal, high normal,
  hypertension grade 1–3). Informational only – **not a diagnosis**; talk to your doctor.

### Blueprints

#### Notification after weighing

[![Import blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fxphil-22%2Fha-beurer-healthmanager%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fbeurer_healthmanager%2Fnotify_after_weighing.yaml)

Sends a push notification to your phone with weight, change since the previous weighing, body fat
and muscle as soon as a new weighing arrives.

#### Blood pressure reminder

[![Import blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fxphil-22%2Fha-beurer-healthmanager%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fbeurer_healthmanager%2Freminder_blood_pressure.yaml)

Reminds you every day at a chosen time if your last blood pressure measurement is older than N days
(uses the sensor *Blood pressure days since last entry*).

#### High blood pressure alert

[![Import blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fxphil-22%2Fha-beurer-healthmanager%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fbeurer_healthmanager%2Falert_high_blood_pressure.yaml)

Notification when a new measurement reaches a threshold (default 160/100 mmHg = hypertension grade 2).
Informational only – not a medical alarm.

#### Unassigned weighing

[![Import blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fxphil-22%2Fha-beurer-healthmanager%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fbeurer_healthmanager%2Fnotify_unassigned_weighing.yaml)

Notification when the scale stores a weighing it could not assign to anybody, so you can assign it in the app.

### Action: get measurements

`beurer_healthmanager.get_measurements` returns the measurements of one account as response data
(newest first) – for scripts, templates or voice assistants. It uses the data already loaded,
so it does not cause extra cloud requests.

```yaml
action: beurer_healthmanager.get_measurements
data:
  config_entry_id: <your entry>   # pick the account in the UI
  category: blood_pressure        # weight, blood_pressure, blood_glucose, ...
  start: "2026-12-01 00:00:00"    # optional
  end: "2026-12-31 23:59:59"      # optional
  limit: 100                      # optional, 1–1000
response_variable: result
```

The response contains `category`, `count` and `measurements`, each with `measured_at` and the
fields of the entry (e.g. `systolic`, `diastolic`, `pulse`).

### Experimental categories – please help

Only scale data could be tested so far. For the other categories sensors are generated from whatever
fields the cloud delivers; units are only assigned for well-known field names. If you own such a device,
please open an issue and attach the **diagnostics** file
(*Settings → Devices & services → beurer HealthManager Pro → ⋮ → Download diagnostics*).
E-mail, password, comments, names and device MAC addresses are removed from it – check it before posting.

## Multiple users on one scale

In HealthManager Pro every person has their own account; the scale stores each person in a user
slot and the app assigns the measurements. Add this integration **once per account** – each person
gets their own device ("HealthManager Pro <first name>") with their own sensors.

Measurements the scale could not assign to anyone are not counted for anybody. Their number is
shown in the sensor *Unassigned scale measurements*; assign them in the app.

## Installation

### HACS (recommended)

[![Open in HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=xphil-22&repository=ha-beurer-healthmanager&category=integration)

1. In HACS, search for **beurer HealthManager Pro** and open it.
2. Download it and restart Home Assistant.
3. *Settings → Devices & services → Add integration → beurer HealthManager Pro*.

If the integration does not show up in the search (for example if HACS has not refreshed its catalog yet),
add it as a custom repository instead: HACS → ⋮ → *Custom repositories* →
`https://github.com/xphil-22/ha-beurer-healthmanager`, type *Integration*, then continue with step 2.

### Manual
Copy `custom_components/beurer_healthmanager` to `<config>/custom_components/`, restart, add the integration.

### Configuration
E-mail and password of your HealthManager Pro account and the region (Europe/World or USA).
Accounts using "Sign in with Google/Apple" need a password set in the app first.

Under *Configure* you can change the polling interval and set an optional **goal weight**.

## Test the API without Home Assistant

The cloud client is the separate library [aiobeurer](https://github.com/xphil-22/aiobeurer),
which comes with a small command line check:

```bash
pip install aiobeurer
python -m aiobeurer                       # EU backend, asks for e-mail/password
python -m aiobeurer --region us           # US backend
python -m aiobeurer --history --json      # complete history as JSON
```

## How it works

- Login: OAuth2 password grant against `https://sso.connect.beurer.com/connect/token`
  with the public client of the app, then refresh tokens. Your password is only sent to beurer.
- Data: `POST https://hmpro.connect.beurer.com/api/v1.1/sync?takeCount=100` (US: `hmpro-us…`)
  returns the latest entries of every category, newest first; entry `id` = measurement time
  (unix seconds). Older pages: `endTime=<oldest id>` (exclusive). The complete history is loaded at
  startup and once a day (to pick up deletions), otherwise only the newest page.
- The integration only **reads** data. It never changes anything in your account.
- Your data goes from the beurer cloud directly to your Home Assistant – no third-party servers.

## License

MIT – see [LICENSE](LICENSE). Provided "as is", without warranty; use at your own risk.
