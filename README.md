# Waqti for Home Assistant

[![Validate](https://github.com/max-krueper/waqti-homeassistant/actions/workflows/validate.yml/badge.svg)](https://github.com/max-krueper/waqti-homeassistant/actions/workflows/validate.yml)
[![HACS](https://img.shields.io/badge/HACS-Integration-41BDF5.svg)](https://hacs.xyz)
[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=max-krueper&repository=waqti-homeassistant&category=integration)

Official Home Assistant integration for **[Waqti](https://www.waqti.app)** — bringing astronomical prayer times (`api.waqti.app/v1`), **Waqti Mosque Network Sync** (`mosques.waqti.app`), Iqamah & Friday Jumu'ah scheduling, and turnkey **Mosque & Home Automation** to Home Assistant.

> **Attribution:** Prayer calculations and mosque schedule metadata are provided by **[Waqti](https://www.waqti.app)** (`api.waqti.app/v1` and `mosques.waqti.app`). Every entity and device exposes Waqti attribution metadata out of the box.

---

## Features

* **Two Setup Modes (Run Both Side-by-Side):**
  1. **Waqti Mosque Network Sync (`mosque_sync`):** Search nearby mosques on `mosques.waqti.app` or enter a mosque slug, `waqti.app/mosques/...` URL, or 5-digit Masjid TV code. Automatically syncs your mosque's calculation standard, `CalculationOverrides`, all 6 Waqti Iqamah rules (`offset` with Ramadan overrides, `before_shuruk`, `fixed` with minimum buffer, `round_up`, `adhan_only`, `none`), Friday Jumu'ah timings, and daily calendar overrides (`dailyOverrides`).
  2. **Manual Configuration (`manual`):** Configure any home or standalone mosque using Home Assistant's coordinates, elevation, and IANA timezone across all **32 Waqti calculation standards** (`Ihtiyat`, `Diyanet`, `Fusul`, `Mwl2007`, `Mwl2009`, `AqrabAlBiladAlNisb`, `UnityThirdNight`, `UmmAlQura`, `Fazilet`, `Custom`, and more), custom `CalculationOverrides`, local Iqamah rules, and Friday Jumu'ah times.
* **Zero API Key Required & Offline Resilient:**
  * Caches complete monthly schedules persistently in Home Assistant `.storage` (`waqti.<entry_id>`).
  * Prefetches the upcoming month automatically starting on day 25.
  * Continues firing Adhan, Iqamah, PA, lighting, and climate automations seamlessly even if your internet connection drops.
* **Zero-Polling Exact Scheduling:** Uses Home Assistant point-in-UTC timers (`async_track_point_in_utc_time`) so sensors roll over cleanly at local midnight, Hijri dates advance immediately at `Maghrib` sunset, and automation triggers fire to the exact second.
* **Localized UI:** Full English, German (`de`), Arabic (`ar`), and Turkish (`tr`) translations.

---

## Installation

### Option 1: HACS (Recommended)

1. Click the badge below (or open **HACS $\rightarrow$ Integrations $\rightarrow$ 3-dots menu $\rightarrow$ Custom repositories** and add `https://github.com/max-krueper/waqti-homeassistant` as category **Integration**):

   [![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=max-krueper&repository=waqti-homeassistant&category=integration)

2. Search for **Waqti Prayer Times & Mosque Automation** in HACS and click **Download**.
3. Restart Home Assistant.
4. Go to **Settings $\rightarrow$ Devices & Services $\rightarrow$ Add Integration** and search for **Waqti**.

### Option 2: Manual Installation

1. Download the latest release archive or clone this repository.
2. Copy `custom_components/waqti/` into your Home Assistant `<config>/custom_components/waqti/` directory.
3. Restart Home Assistant and add **Waqti** under **Settings $\rightarrow$ Devices & Services**.

### Removal

1. Go to **Settings $\rightarrow$ Devices & Services $\rightarrow$ Waqti**, open the entry's 3-dots menu, and select **Delete**.
2. Optionally remove the integration from **HACS $\rightarrow$ Integrations** and delete `<config>/custom_components/waqti/`.

---

## Configuration & Options

### Initial Setup (`Config Flow`)
* **Waqti Mosque Network Sync:**
  * Enter a **Mosque slug, URL, or 5-digit TV code** (for example `al-salam-berlin` or `https://www.waqti.app/mosques/al-salam-berlin`) — no authentication required.
  * Or leave the identifier blank to search mosques around Home Assistant's latitude/longitude within 1–50 km.
* **Manual Configuration:**
  * Defaults to your Home Assistant `latitude`, `longitude`, `elevation`, and `timezone`.
  * Select from 32 `CalculationMethod` standards, `Asr` juristic shadow (`OneShadowLength` vs. `TwoShadowLength`), `FajrMode` (`Standard` vs. `Ihtiyat`), and `Usage Profile` (`Home` vs. `Mosque`).
* **Reconfigure:** Use **Reconfigure** on the integration card to switch mosques, coordinates, or standards without losing entity IDs.

* **Manual Mode OptionsFlow (`Configure`):**
  * **Automation Lead & Silence Times (Both Modes):** `pre_adhan_minutes` (default `10`), `pre_iqamah_minutes` (default `5`), `pre_iqamah_countdown_seconds` (default synced from Mosque Studio or `0`), `imsak_offset_minutes` (default synced or `10`), `suhur_warning_minutes` (default `30`), `silence_minutes` (default `12`).
  * **Calculation Method & Overrides (Manual Mode):** Custom `fajrAngle`, `ishaaAngle`, high-latitude `fajrMethod`/`ishaaMethod`, `endIshaaMethod`, minute rounding, Hijri moon-sighting `dateAdjustment` (`-2..+2`), and per-prayer `methodSecurity` minute offsets.
  * **Local Iqamah & Multi-Shift Jumu'ah Rules (Manual Mode):** Per-prayer Iqamah mode (`none`, `offset`, `fixed`, plus `before_shuruk` for Fajr) and up to 3 weekly Friday Jumu'ah Khutbah & Iqamah shifts.
  * **Ramadan & Eid Prayers (Manual Mode):** Optional `Taraweeh`, `Qiyam al-Layl`, and `Eid al-Fitr` / `Eid al-Adha` timings (automatically matching `1 Shawwal` / `10 Dhu al-Hijjah` when no manual Gregorian date is set).

---

## Entities & Triggers

### Sensors (`sensor.*`)

| Entity Key | Device Class / Unit | Enabled Default | Description |
| :--- | :--- | :---: | :--- |
| `fajr`, `shuruk`, `dhuhr`, `asr`, `maghrib`, `ishaa` | `timestamp` | Yes | Core daily prayer & sunrise instants (attributes: `local_time`, `validity`, `security_minutes`, `solar_elevation`) |
| `imsak` | `timestamp` | Yes | Daily fasting safety margin (`Fajr - imsak_offset_minutes`) |
| `fajr_certain` | `timestamp` | Auto (`Ihtiyat` mode) | Precautionary `Fajr` certainty entrance (`fajrCertain`) |
| `duha`, `istiwa`, `asr_end` | `timestamp` | Yes | Morning Duha start, Solar Zenith (*Istiwa*), and sunset Karahah start |
| `half_night`, `third_night` | `timestamp` | Yes | Islamic Midnight and Last Third of the Night (*Tahajjud*) |
| `fasting_duration` | `duration` (`h`) | Yes | Total Fajr-to-Maghrib fasting window length for today |
| `asr_two_shadow`, `end_ishaa`, `first_third_night`, `first_third_shuruk`, `night_duration`, `sunshine_duration` | `timestamp` / `duration` | No | Optional Hanafi 2x shadow, night segments, and daylight/night lengths |
| `fajr_iqamah`..`ishaa_iqamah`, `next_iqamah_time` | `timestamp` | Mosque / Iqamah | Congregation Iqamah instants and next upcoming Iqamah |
| `jumuah_khutbah`, `jumuah_iqamah`, `jumuah_2_*`, `jumuah_3_*` | `timestamp` | Per configured shift | Upcoming Friday Jumu'ah Khutbah & Iqamah instants (up to 3 shifts, with language & hall/imam attributes) |
| `taraweeh`, `qiyam`, `eid_prayer` | `timestamp` | When configured | Ramadan Taraweeh, Qiyam al-Layl, and upcoming Eid al-Fitr / Eid al-Adha Salah (with Takbirat attributes) |
| `active_announcement`, `khutbah_topic`, `mosque_info` | text | Mosque Sync | Active mosque bulletin/flash notice, weekly Khutbah topic/Khatib, and public directory metadata (`facilities`, `women_area`, `website`, `donation_url`, `zakat_al_fitr_note`, `fidyah_note`) |
| `current_prayer`, `next_prayer`, `next_prayer_time` | `enum` / `timestamp` | Yes | Current prayer window and next upcoming prayer (rolls to tomorrow's Fajr after Ishaa) |
| `hijri_date` | text | Yes | Sunset-aware Hijri date (advances to `hijriDateAfterMaghrib` at Maghrib) |
| `qibla_bearing`, `qibla_distance` | `°` / `km` | Yes | Local WGS-84 ellipsoidal bearing and distance to the Kaaba |

### Binary Sensors (`binary_sensor.*`)

* `prohibited_prayer_time`: `on` during the three classical *Karahah* intervals (`sunrise`, `istiwa`, `sunset`) with `reason` attribute.
* `fasting_active`: `on` between `Fajr` and `Maghrib`.
* `ramadan_active`: `on` throughout Hijri month 9 (respecting Maghrib rollover).
* `congregation_window`: `on` from `pre_adhan` through `iqamah + silence_minutes` (covering all Friday Jumu'ah shifts).
* `combine_ishaa`: `on` when Waqti calculates high-latitude Maghrib/Ishaa combining conditions (`combineIshaa`).
* `urgent_announcement`: `on` (Mosque Sync) when an active urgent mosque notice (e.g. Janaza) is published.

### Calendar (`calendar.*`) & Mosque Logo (`image.*`)

* `prayer_calendar`: Home Assistant `CalendarEntity` populated from local monthly caches (and fetching missing calendar months on demand) with daily Adhan-to-Iqamah blocks, Shuruk, all Jumu'ah shifts, Taraweeh/Qiyam, and Eid prayers.
* `mosque_logo` (Mosque Sync): Native `ImageEntity` serving your mosque's verified PNG/JPEG logo from Waqti Mosque Studio for hallway wall tablets.

### Events (`event.*_prayer_event`) & Visual Device Triggers

Fires exact point-in-time events on both `EventEntity` and the `waqti_event` event bus (exposed in the visual Automation Editor as **Device Triggers**):
`pre_adhan`, `adhan`, `pre_iqamah`, `pre_iqamah_countdown`, `iqamah`, `imsak`, `suhur_warning`, `iftar`, `jumuah_khutbah`, `jumuah_iqamah`, `third_night_start`, `taraweeh`, `qiyam`, `eid_takbirat`, `eid_salah`, `mosque_announcement`.

### Actions (`waqti.*`)

* `waqti.refresh_schedule`: Manually triggers an immediate sync of your mosque profile, Iqamah rules, announcements, and monthly schedule (protected by a 30-second cooldown per config entry; optionally targets a specific `entry_id`).

---

## Ready-to-Use Automation Blueprints & Dashboard

### How Blueprints Work (No Coding Needed)

Every Waqti blueprint opens as a guided, numbered form in Home Assistant with plain-English explanations:

1. **Click any Import Blueprint button below** (or go to **Settings $\rightarrow$ Automations & Scenes $\rightarrow$ Blueprints** in Home Assistant).
2. **Follow the numbered sections** — pick your Waqti schedule from the filtered dropdown, choose your speakers, locks, thermostats, or lights, and fill in only the optional extras you want.
3. **Click Save** — optional lead minutes (such as Pre-Adhan, Pre-Iqamah, or Suhur reminder) can be changed anytime under **Settings $\rightarrow$ Devices & Services $\rightarrow$ Waqti $\rightarrow$ Configure $\rightarrow$ Automation lead & silence times**.

Import directly into your Home Assistant instance in one click:

1. **Home Call to Prayer (Adhan) Speaker & Fasting Reminders** — Play the Adhan on smart speakers (with an optional special dawn Fajr audio file), pause active TVs automatically, and send Suhur/Iftar alerts to Home Assistant or your phone:  
   [![Import Blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fmax-krueper%2Fwaqti-homeassistant%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fwaqti%2Fhome_adhan_media_player.yaml)

2. **Mosque Sound System (PA) & 'Silence Phones' Sign** — Turn on amplifier relays at your chosen moment (before Adhan, at Adhan, or before Iqamah) and before Friday Jumu'ah, light up "Silence Your Phones" signage before congregation stands, and power down safely afterward (with a manual lecture/Taraweeh override switch):  
   [![Import Blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fmax-krueper%2Fwaqti-homeassistant%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fwaqti%2Fmosque_pa_and_iqamah.yaml)

3. **Pre-Prayer Room Heating, Cooling & Welcome Lights** — Pre-heat/cool rooms and turn on wudu/hall/entrance lights before Fajr, daily prayers, or Friday Jumu'ah (either at Waqti's Pre-Adhan/Suhur reminders or a custom number of minutes before Fajr for slow floor heating), then return to an energy-saving temperature afterward:  
   [![Import Blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fmax-krueper%2Fwaqti-homeassistant%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fwaqti%2Fmosque_home_hvac_lighting_prep.yaml)

4. **Mosque News Alerts, Ramadan Nights & Eid Helper** — Forward mosque bulletins and urgent notices straight to your phone, turn on lights and send alerts for Taraweeh, Qiyam, and Eid morning, and play a soft countdown bell before standing for prayer:  
   [![Import Blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fmax-krueper%2Fwaqti-homeassistant%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fwaqti%2Framadan_eid_and_announcements.yaml)

5. **Mosque Automated Door Access & Lock Control** — Choose clearly when doors unlock for daily prayers, set a custom minutes-before-Fajr or fixed morning clock time, optionally keep the mosque open all day on Fridays (morning through after Ishaa), protect anyone still inside via motion sensors, and extend evening closing for Taraweeh in Ramadan:  
   [![Import Blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fmax-krueper%2Fwaqti-homeassistant%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fwaqti%2Fmosque_door_access_control.yaml)

6. **Wudu Hot-Water Pump & Running-Tap Safety Check** — Start hot-water recirculation pumps before Adhan (either at Waqti's Pre-Adhan reminder or exact Adhan time), switch off at congregation Iqamah, text the caretaker if flow/leak sensors detect a running tap afterward, and optionally close main motorized water valves overnight after Ishaa:  
   [![Import Blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fmax-krueper%2Fwaqti-homeassistant%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fwaqti%2Fmosque_wudu_water_manager.yaml)

7. **Friday Prayer (Jumu'ah) Quiet Sermon Fans & Overflow Hall** — Power overflow rooms for Friday prayers, lower fan noise during the Khutbah sermon, boost fresh-air flushing between multiple Friday shifts or on high CO₂, and shut down after the final Friday congregation:  
   [![Import Blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fmax-krueper%2Fwaqti-homeassistant%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fwaqti%2Fmosque_jumuah_ventilation_and_overflow.yaml)

8. **Lobby Prayer-Time TVs & Outdoor Mosque Lights** — Wake hallway Masjid TVs for prayer schedules, sleep them overnight (automatically extending through Taraweeh in Ramadan), and control outdoor entrance/minaret lights and festive Ramadan/Eid lighting scenes:  
   [![Import Blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fmax-krueper%2Fwaqti-homeassistant%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fwaqti%2Fmosque_displays_and_exterior_lights.yaml)

9. **Nightly Mosque Shutoff & Open-Window Safety Check** — Switch off tea-kitchen appliances, classroom plugs, and non-essential hall lights after Ishaa (or after Taraweeh in Ramadan) and text the caretaker if any door/window sensor or room motion sensor is still active:  
   [![Import Blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fmax-krueper%2Fwaqti-homeassistant%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fwaqti%2Fmosque_night_closing_check.yaml)

10. **Friday Sermon (Khutbah) Livestream & Recording Helper** — Start cameras, capture plugs, or OBS scenes when the Friday sermon begins (with synced speaker & topic alerts for media volunteers), then switch to standby or stop cleanly when Friday congregation stands:  
    [![Import Blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fmax-krueper%2Fwaqti-homeassistant%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fwaqti%2Fmosque_khutbah_livestream.yaml)

### Masjid Kiosk / Wall-Tablet Lovelace Dashboard

A turnkey Sections-layout Lovelace view featuring the Mosque Logo, Urgent/Bulletin cards, Adhan/Iqamah timetable, Jumu'ah & Khutbah card, Fiqh binary tiles, and Prayer Calendar is included in [`examples/dashboards/waqti_wall_tablet_dashboard.yaml`](examples/dashboards/waqti_wall_tablet_dashboard.yaml).

---

## Data Update & Caching Policy

* **Manual Mode:** Fetches one month at a time from `https://api.waqti.app/v1/prayer/times/month` (`GET` for presets, `POST` when `CalculationOverrides` are active) and caches it persistently in `.storage/waqti.<entry_id>`, prefetching the next month starting on day 25 (~1–2 API requests per month).
* **Mosque Sync Mode:** Polls `https://mosques.waqti.app/api/v1/mosques/{slug}` every `12h + random(0..30m)` jitter. Monthly prayer times are recalculated only when `updatedAtEpochSeconds` or the month changes.
* **Known Limitations:** Public Mosque Network Sync operates strictly on published mosques (`isPublished = true`). Unpublished drafts require publishing in [Waqti Mosque Studio](https://www.waqti.app/mosques) first.

---

## Maintainer Publishing Checklist (HACS Default & HA Brands)

1. Push this repository to `https://github.com/max-krueper/waqti-homeassistant` with repository topics (`home-assistant`, `hacs`, `integration`, `prayer-times`, `mosque`, `waqti`) and confirm the **Validate** GitHub Actions workflow (`lint_and_test`, `hassfest`, `hacs`) passes.
2. Open a PR on [`home-assistant/brands`](https://github.com/home-assistant/brands) adding:
   * `custom_integrations/waqti/icon.png` (256x256 PNG, transparent background)
   * `custom_integrations/waqti/icon@2x.png` (512x512 PNG)
   * `custom_integrations/waqti/logo.png` (light/dark brand logo per `home-assistant/brands` guidelines)
   Once merged, remove `ignore: brands` from `.github/workflows/validate.yml`.
3. Tag `v0.1.0` to publish the first GitHub Release via `.github/workflows/release.yml`.
4. Open a PR on [`hacs/default`](https://github.com/hacs/default) adding `"max-krueper/waqti-homeassistant"` alphabetically to the `integration` list.
5. **Phase 2 (Home Assistant Core Graduation):** Extract `custom_components/waqti/api/` into a standalone `aiowaqti` package on PyPI published via GitHub Actions OIDC Trusted Publishing, pin `"requirements": ["aiowaqti==0.1.0"]`, and open a Bronze/Silver Core PR on `home-assistant/core`.

---

## Troubleshooting

* **Unable to reach Waqti APIs during setup:** Verify DNS/outbound HTTPS access from Home Assistant to `api.waqti.app` and `mosques.waqti.app`.
* **Mosque not found (Repair notification):** If a synced mosque is deleted or made private, Home Assistant creates a Repair issue under **Settings $\rightarrow$ System $\rightarrow$ Repairs**. Use **Reconfigure** on the integration card to select another active mosque.
* **High-latitude `Invalid` warning:** For polar latitudes during extreme seasons, open **Configure $\rightarrow$ Calculation Method & Overrides** and enable a high-latitude fallback method (`fajr_method` / `ishaa_method`).
* **Reboot / clock-jump protection:** Point-in-time events older than `90` seconds when Home Assistant resumes are automatically suppressed so delayed Adhan/Iqamah PA automations never fire hours late.
* **Diagnostics:** Download redacted diagnostics from **Settings $\rightarrow$ Devices & Services $\rightarrow$ Waqti $\rightarrow$ Download diagnostics** before opening a GitHub issue (exact latitude/longitude coordinates are automatically redacted).

---

## Contributing & Architecture

Developers interested in contributing, running local quality checks, or exploring the integration's modular structure (`api/`, `coordinator.py`, `schedule_engine.py`, `models.py`) can find full architecture notes and setup steps in **[CONTRIBUTING.md](CONTRIBUTING.md)**.

---

## License & Terms

* **Integration Code:** Licensed under the **[Apache License 2.0](LICENSE)** (see also [NOTICE](NOTICE)).
* **Trademarks & Data Terms:** "Waqti" names, logos, and domains remain trademarks of Waqti. Usage of prayer calculations from `api.waqti.app` and Mosque Directory data from `mosques.waqti.app` remains governed by Waqti's Terms of Use and visible attribution requirements.
