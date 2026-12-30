# EcoFlow Scheduler

Controls how fast an **EcoFlow DELTA Pro** charges from the wall, by rules you set, and shows when your home had
electricity. For Windows and macOS (a tray / menu-bar app), plus an Android app with a home-screen widget that monitors.

- **Charging rules:** time windows, battery-level steps, temporary overrides and a default power.
- **Live view:** battery, charging and output power, and energy graphs.
- **Outage history:** real time without electricity, compared with the published outage schedule
  (**DTEK Odesa region only**).
- **Several devices:** computers and phone fill each other's gaps through a shared folder or a private GitHub repository.

> **Unofficial project, use at your own risk.** It is not affiliated with or endorsed by EcoFlow or DTEK. It signs in
> to EcoFlow's app cloud the way the mobile app does, through an undocumented interface that can change or stop working
> at any time, and it changes a charging setting on real hardware. There is no warranty of any kind.

![Dashboard on Windows](docs/images/windows-dashboard.png)

<details>
<summary>More screenshots</summary>

**Charging rules**

![Control tab](docs/images/windows-control.png)

**Outages compared with the schedule**

![Time without electricity](docs/images/windows-statistics.png)

**Android**

<img src="docs/images/android.png" alt="Android app: dashboard and statistics" width="600">

**Android home-screen widget**

<img src="docs/images/android-widget.png" alt="Android widget: battery, power figures and today's timeline" width="360">

</details>

## Supported devices

| Unit | Status |
|---|---|
| DELTA Pro (original) | Supported; the only model this was built and tested on |
| DELTA Max, DELTA mini | **Untested.** They use the same messages according to [hassio-ecoflow-cloud](https://github.com/tolwi/hassio-ecoflow-cloud). Their charging range is smaller (DELTA Max 100-2000 W, DELTA mini 200-900 W), so keep **every** rule inside it |
| DELTA 2, DELTA 3, DELTA Pro 3 and other newer series | Not supported (different messages) |

If you try an untested model, start with automation off and check that the readings look right.

## Download

| Platform | File |
|---|---|
| Windows | [EcoFlowScheduler.exe](https://github.com/worzrens/ecoflow-scheduler/releases/latest/download/EcoFlowScheduler.exe) |
| macOS (Apple Silicon) | [EcoFlowScheduler-macos.zip](https://github.com/worzrens/ecoflow-scheduler/releases/latest/download/EcoFlowScheduler-macos.zip) |
| Android 8 or newer | [EcoFlowWidget.apk](https://github.com/worzrens/ecoflow-scheduler/releases/latest/download/EcoFlowWidget.apk) |

There is a single [release](https://github.com/worzrens/ecoflow-scheduler/releases), always built from the newest code.
The apps do not update themselves: download again and replace the old file.

The builds are not signed by a known publisher, so your system will warn you:
- **Windows:** SmartScreen says "Windows protected your PC". Choose *More info* > *Run anyway*.
- **macOS:** right-click the app > *Open*, or run `xattr -cr EcoFlowScheduler.app`.
- **Android:** allow installing from the app you opened the file with.

Prefer to run the code yourself? See [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md).

## Quick start (computer)

1. Put the program in a folder where it can stay, and start it.
2. In **Settings** enter your EcoFlow account e-mail and password, the device serial number and the API host
   (`api-e.ecoflow.com` for Europe, `api.ecoflow.com` otherwise).
3. Check on the **Dashboard** that the readings match your unit.
4. In **Control** set your rules, switch **Automation** on and press **Save & apply**.
   Automation is off on a new install, so nothing is changed on the unit before this.

Closing the window keeps the app running in the tray (menu bar on macOS). *Start with Windows* / *Start at login* is in
Settings. Rules apply only while the computer is awake and the app is running; otherwise the unit keeps its last limit.

**Your data:** the password and tokens are kept in the Windows Credential Manager, macOS Keychain or Android keystore.
History (7 days) and settings stay on your device, in `%APPDATA%\EcoFlowScheduler\` or
`~/Library/Application Support/EcoFlowScheduler`, unless you turn on syncing.

## Charging rules

The first rule that applies wins:

1. **Temporary rule** - X watts for some minutes or hours, then back to the normal rules.
2. **Schedule** - windows with weekdays, from/to (may cross midnight) and watts; the first match wins.
3. **Dynamic** - power by battery level, in two or three steps. It steps up exactly at the level you set and steps
   back only 2 % below it, so it does not flicker.
4. **Default** power.

The range is 200-2900 W. A command is sent only when the unit's own limit differs from the rules.

**Running it on two computers** is fine if both have the same rules (syncing copies them). If something keeps changing
the limit back (different rules elsewhere, or the EcoFlow app), the app pauses after 4 commands in 10 minutes and shows
"conflict - paused"; press *Save & apply* to resume.

## Outage history and schedule

**Time without electricity** shows each day as a timeline: electricity, outage, or no data. It is based on whether the
unit saw mains voltage, so the unit must be plugged into the wall socket you care about.

**Unrecorded time** (computer asleep, app closed) is filled from your other devices if syncing is on. Otherwise it is
estimated from the neighbouring readings and, where the battery level tells enough, from how far it dropped. Estimates
are guesses: click the block (on Android tap it in *Statistics*) and mark it **electricity** or **no electricity**.
Recorded data always wins over a mark.

**Planned outages** are available for the **DTEK Odesa region only** (other DTEK sites block automated requests). Pick
the region and queue in *Settings > Outage schedule*. The schedule is read every 10 minutes, saved day by day, and shown
as orange outlines; *Compare with schedule* draws it over the real outages.

**Emergency outages** and repairs are not part of that schedule: DTEK publishes them per address. Enter your city, street
and house in the same settings section to see them as violet outlines. They are looked up together with the schedule;
only what is off right now is published, so an outage is recorded only if a computer was running while it lasted. The
address is sent to the DTEK site. With syncing on, your other computers get it too, and the phone shows the outages found.

If DTEK blocks the automatic fetch, the same settings section can take the schedule from your own browser (the app
listens on `127.0.0.1:47321` only):
- **Automatic:** install Violentmonkey or Tampermonkey and press *Install auto-send script*. Each visit of the DTEK page
  then sends the schedule to the running app. (In Chrome, Tampermonkey also needs *Allow user scripts*.)
- **Bookmark:** press *Copy bookmark code & open page*, save the code as a bookmark's address and click it on that page.
  If the browser blocks sending, the schedule is copied instead; use *Paste from clipboard*.

## Sync between devices (optional)

Syncing shares, between your own installs:
- power history and manual marks,
- charging rules, the temporary rule, the automation switch and the outage region, queue and address (the newest change wins),
- the saved outage schedule and emergency outages.

Passwords and tokens are never shared. Each install writes only its own files. A rule change is published at once; a
computer that sees the unit's limit changed by someone else checks for it (after about 10 seconds) before overriding.
Update all your computers together, as older versions do not wait.

| | Shared folder | Private GitHub repository |
|---|---|---|
| Store | a folder synced by OneDrive, Dropbox, Syncthing, a NAS ... | a private repository (git is not needed) |
| How often | every 5 minutes and on close | every 30 minutes and on close |
| Works with Android | no | yes |

**GitHub setup**

1. Create a **private** repository for the data, with *Add a README* ticked. Do not use a public one.
2. In GitHub *Settings > Developer settings > Fine-grained tokens*, create a token with access to **only that
   repository** and the permission **Contents: Read and write**.
3. In each app enter `owner/name` and the token, then press *Connect*.

On a computer, public repositories and read-only tokens are refused.

## Android

The Android app **monitors only**; rules are changed on a computer.

- **App:** *Dashboard* (live battery and power), *Statistics* (outages, schedule and power graphs) and *Settings*.
- **Widget** (about 4x4 cells, resizable): battery, input, charging, output and limit, plus a timeline for 1, 3 or
  7 days. In 1d / 3d, swipe up and down; 1d goes on into tomorrow.

**Setup:** in *Settings* connect the EcoFlow account, then the data repository, and add the widget. History and the
outage schedule come from the repository, so they need syncing set up on a computer. A read-only token also works on
the phone, but then your computers never receive its readings and marks, and they can disagree.

**Updates:** with the screen on, the widget refreshes every 30 seconds (the repository every 5 minutes) through a
background service. When the unit has no mains and 20 % or less left, this speeds up to every 10 seconds at 10 %, and
with the screen off it is also read every 1-5 minutes (Android may delay that). Otherwise, with the screen off or auto
update disabled in *Settings*, it is every 15 minutes at best. The unit's own percentage can drop much faster than usual
near the end, so do not count on the last 20 %. If
updates stop, set the app's battery use to *Unrestricted*.

## Development

Running from source, building, tests, releases and signing: [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md).

## License

[MIT](LICENSE)
