# Guidance Lab – code structure

For developers. How to install and use the app is in the [README](../README.md).

## Layout

The core (`guidance/`) does not depend on Qt; the user interface lives in `guidance/gui/`.

```
guidance_lab.py              entry point
guidance/
  sdk.py                     ctypes binding for DJI_guidance.dll (MSVC-mangled names)
  events.py                  data types and decoding of the C structs
  geometry.py                camera mounting, disparity <-> depth, depth -> 3D
  filters.py                 depth noise filters (display only)
  telemetry.py               latest values and rate per event type
  recording.py               the .grec format
  i18n.py, locale/           translations
  sources/                   data sources: device.py (SDK), simulator.py, playback.py
  gui/
    main_window.py           main window: ties together source, worker thread, panel and tabs
    control_panel.py         side panel (device, subscription, display, exposure)
    image_view.py            images tab and color legend
    depth_view.py            color maps, distance range, auto range
    overview.py  plots.py  cloud.py  raw_view.py     the other tabs
    snapshot.py              snapshots
    worker.py                worker thread for blocking SDK calls
    theme.py                 colors and style
tools/
  fetch_sdk.py               downloads DJI's DLL and header into vendor/
  analyze_recording.py       summarizes recordings
  i18n_messages.py           lists translatable strings / missing translations
  make_screenshots.py        regenerates the README screenshots from the simulator
docs/                        this file and the README screenshots
tests/                       unit tests for the core and the translations
```

## Data flow and threads

```
 source thread                        GUI thread (QTimer, every 30 ms)
 ─────────────                        ───────────────────────────────
 SDK callback / simulator / playback
   └─ Event ──► queue ──────────────► MainWindow._tick()
                                         ├─ EventStats.note()      rate per type
                                         ├─ TelemetryState.update() latest values
                                         ├─ TelemetryPlots.push_event()
                                         ├─ Recorder.write()       when recording
                                         └─ newest ImageFrame ──► ImageGrid / CloudView
```

- **Sources** (`guidance/sources/`) deliver `Event` objects from their own thread to a sink function.
  The real device does this from the SDK's callback thread; the callback copies the data out and
  must never raise back into C.
- **Blocking calls** (`open`, `apply`, `close`, exposure) go through `gui/worker.py`, one at a time,
  so the GUI never waits on the device. Results come back to the GUI thread as Qt signals.
  Closing the window while such a call runs (connecting can take ~20 s) is deferred until it has
  finished, so the device is always released.
- **A source that stops by itself** (e.g. a playback file that disappears) calls
  `Source.report_stopped()`; the GUI then drops the source and shows the error instead of
  staying in "Streaming".
- **Only the newest image** is drawn per tick; telemetry is plotted in full. Plots, raw data and the
  overview refresh at ~15 Hz, the 3D cloud at ≤10 Hz and only while its tab is visible.
- **Depth for display** goes through `DepthView` (`gui/depth_view.py`): optional noise filter, then
  the color map and range. Recordings and snapshots always store unfiltered data.

## Things worth knowing

- **`frame_index` is always 0** from the real device. Use `time_stamp` (ms) to order data, and never
  use `frame_index` as a cache key (the depth filter compares frame objects instead; there is a
  regression test for this).
- **Disparity → depth** is done in one place: `ImageFrame.depth_of()` / `geometry.disparity_to_depth()`.
  Offline sensors report zero calibration; `geometry.usable_cali()` falls back to typical values.
- **The SDK DLL** is C++ without `extern "C"`, so `sdk.py` looks functions up by their mangled names.
  The VS2013 build imports the debug C++ runtime; use the VS2010 build.
- **Direction keys** (`events.DIR_KEY`: front/right/rear/left/down) are used for file names and data;
  `DIR_NAMES`/`DIR_SHORT` are UI text and are translated.

## Translations

All UI text goes through `guidance.i18n.tr()`, with the English text as the message id.
`N_()` marks module-level constants that are translated where they are shown (the language can be
chosen after import). Missing translations fall back to English.

Translations live in `guidance/locale/<code>.py`. To add a language:

1. Copy `guidance/locale/sv.py` to e.g. `guidance/locale/de.py` and translate the values (keep `{placeholders}`).
2. Add the language to `LANGUAGES` in `guidance/i18n.py`.
3. Run the tests. `tests/test_i18n.py` fails if a string is missing, unused, or has mismatched placeholders.
   `tools\i18n_messages.py --missing de` lists what is left.

## Tests

```powershell
.venv\Scripts\python -m unittest discover -s tests -v
```

The tests need neither Qt nor hardware; the simulator stands in for the device.

## Screenshots

The README screenshots come from the simulator, so they never show a real room:

```powershell
.venv\Scripts\python tools\make_screenshots.py
```
