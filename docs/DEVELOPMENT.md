# Development

## Run from source

Python 3.12 or newer.

```
pip install -r requirements.txt
python main.py            # or: python main.py --minimized
```

For development, `.env` (`EF_EMAIL`, `EF_PASSWORD`, `EF_SN`, `EF_API_HOST`, see `.env.example`) is used as a fallback
for the Settings tab and migrated. `ECOFLOW_DATA_DIR` overrides the data folder.

## Build

**Windows:** `tools\rebuild.cmd` (or `powershell -File tools\rebuild.ps1`) runs the tests, force-closes the running app,
rebuilds `dist\EcoFlowScheduler.exe` and launches it. Options: `-NoTests`, `-NoLaunch`, `-Minimized`, `-DryRun`. A
failing test stops it before the app is touched. By hand:

```
pip install -r requirements-dev.txt
python -m PyInstaller --noconfirm --clean --onefile --windowed --name EcoFlowScheduler --icon assets/app.ico --collect-submodules keyring.backends main.py
```

**macOS** (needs a Mac; PyInstaller cannot cross-compile):

```
pip install -r requirements.txt pyinstaller
python packaging/make_icns.py
pyinstaller --noconfirm packaging/macos.spec      # -> dist/EcoFlowScheduler.app
```

The app is unsigned. For a clean install, sign it with a Developer ID certificate and notarize it
(`codesign --deep --options runtime ...`, `xcrun notarytool submit ...`; needs an Apple Developer account).
It runs as a menu-bar app without a Dock icon (`LSUIElement`); Cmd+Q quits, the close button only hides the window.
"Start at login" writes `~/Library/LaunchAgents/com.ecoflowscheduler.app.plist`.

**Android:** `gradle -p android testReleaseUnitTest assembleRelease` (JDK 17, Gradle 8.9, Android SDK).

## GitHub builds and the release

`.github/workflows/build.yml` builds Windows, macOS and Android on every push to `main` (docs-only changes excepted),
on `v*` tags and on demand. After a successful build of `main` it deletes the previous release and publishes one new
release tagged `latest`, so the download links in the README stay the same. If GitHub reports an unsupported macOS runner
configuration, the pinned image was retired: use `macos-latest`.

### Android signing

Without a stable signing key each build gets a new one, and Android then requires uninstalling before an update. Create
a key once and keep the file private, outside the repository:

```
keytool -genkeypair -keystore release.jks -alias ecoflow -keyalg RSA -keysize 2048 -validity 10000
```

Then add two repository secrets: `ANDROID_KEYSTORE_B64` (the file, base64) and `ANDROID_KEYSTORE_PASSWORD`.

## Tests and scripts

```
python -m pytest tests             # rules, history, sync, schedule
python tests/smoke_ui.py shots     # renders the UI with fake data to PNGs
python tests/live_check.py         # read-only check against a real unit
python tools/make_screenshots.py   # docs/images from made-up data (needs Chrome or Edge); the widget shot is from a phone
python -m ecoflow_app.sync --days 7 [--sync]   # coverage report of the merged history
```

Also: `ef_set_ac_power.py <watts>` (one-off setter) and `probe.py` (raw message dump).

## How it works

- **Polling:** a full-state request every 3 s while the window is visible, every 20 s in the tray. The unit also pushes
  partial updates about once a second; they are merged (at most 2 per second).
- **Status:** charging / discharging / full / on grid comes from mains voltage (`inv.acInVol`) and net power.
  History rows without a grid flag are classified by AC input power.
- **History:** `history.db` keeps 7 days of samples, one per 30 s. After sleep the app reconnects by itself.
- **Two controllers:** every copy compares the unit's reported limit with its rule result and sends only on a mismatch.
  When the limit is changed by someone else, a copy with syncing on first fetches the others' settings
  (`RuleEngine.ask_others`). Inside the dynamic hysteresis band a copy keeps what the unit is doing, so equal rules always agree. Temporary rules
  are synced like the other rules.
- **Sync files:** `ecoflow-history/<serial>/<machine id>/` holds power history (`<UTC day>.jsonl` in a folder,
  `<UTC hour>.jsonl` on GitHub), `settings.json`, `schedule.json` and `marks.json`. Files older than about 9 days are
  removed. The token needs only a handful of API calls per sync.
- **Outage estimates:** blocks of one kind separated by less than 2 minutes count as one. When readings stop on mains,
  the battery drop across the gap dates the start of the outage; if the battery rose, the gap is short, a full-battery
  sag explains the drop, or the gap follows a recorded outage, the neighbouring data decides.
- **Schedule:** the source is `dtek-oem.com.ua/ua/shutdowns` (about 160 KB per download). It serves only today and
  tomorrow, so every day seen is saved. Half-hour accuracy; day keys are Kyiv midnights.
- **Emergency outages:** the same page's `POST /ua/ajax` (`getHomeNum`: city + street, needs the page's CSRF token and
  cookies) answers with what is off at every house right now. The start time identifies an outage; its estimated end is
  updated while it lasts and becomes the time of the first lookup that no longer lists it. `schedule.json` carries them
  under `emergencies`. Rolling outages reported there are skipped, as the schedule already has them.
- **Layout:** the dashboard rearranges itself by window shape; on Statistics, drag the gap between cards to resize them.
- **Android:** a small Java app; its screens are a bundled page (`android/app/src/main/assets/app`) that loads nothing
  from the network. The timeline logic is a port of `ecoflow_app/power.py`: after changing it, update `Segments.java`
  and run `python tools/make_android_golden.py`.
