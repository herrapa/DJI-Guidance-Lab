# Guidance Lab

Reads out all data that a DJI Guidance sends over USB and shows it in a GUI:
greyscale images (left/right), depth and disparity images from all five
sensors, ultrasonic range, fused obstacle distance, velocity, IMU
(acceleration + attitude) and "motion" (global position and velocity), plus a
3D point cloud.

Built with **Python 3.9 + PySide6 (Qt) + pyqtgraph + numpy**. It talks to the
device through DJI's official SDK DLL
([dji-sdk/Guidance-SDK](https://github.com/dji-sdk/Guidance-SDK), `lib/2010/x64/DJI_guidance.dll`)
using `ctypes`. The 2013 build of the DLL needs Visual Studio's debug runtime and does not work.

The UI is in English by default and can be switched to Swedish (see [Languages](#languages)).

## 1. Driver (once)

Guidance shows up in Windows as `USB\VID_FFF0&PID_D009` without a driver.
The SDK DLL talks to the device through **libusb-win32** (`libusb0.dll` / `libusb0.sys`),
so that driver has to be bound to the device:

1. Download **Zadig** from <https://zadig.akeo.ie/> and run it (it asks for administrator rights).
2. *Options → List All Devices*, pick the device with USB ID `FFF0 D009`.
3. Choose the **libusb-win32** driver (not WinUSB) and click *Install Driver* (or *Replace Driver*).
4. Check that `C:\Windows\System32\libusb0.dll` exists afterwards.

Alternatively, DJI's *Guidance Assistant* installs a driver of the same kind.

The Guidance Core needs external power (USB does not power it). It takes a few
seconds after power-on before it responds; `init_transfer` waits up to 20 s.

## 2. Run

```powershell
.venv\Scripts\python guidance_lab.py
```

The simulator runs without hardware:

```powershell
.venv\Scripts\python guidance_lab.py --sim
```

### New machine

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python tools\fetch_sdk.py
```

DJI's repository has no license file, so `DJI_guidance.dll` and `DJI_guidance.h` are not in Git.
`tools/fetch_sdk.py` downloads them into `vendor/` from a pinned commit and checks their SHA-256.

## 3. Usage

- **Source**: *Guidance (USB)*, *Simulator* or *Playback* of an earlier recording (`.grec`).
- **Subscription**: tick the image streams you want per direction and click *Apply*.
  USB bandwidth is limited. Depth/disparity only works for two directions at a time,
  and with many images the frequency should be lowered (5/10/20 Hz). SDK error codes appear in the log.
  *Use the configuration stored in the device* lets the Guidance Assistant settings decide.
- **Tabs**
  - *Images*: one tile per stream. Hover over a tile to read depth (m), disparity (px and m) or intensity at that pixel.
  - *Overview*: top-down view with obstacle distance per direction (filled sectors), ultrasonic (dashed arcs) and height (bar).
  - *Plots*: time series with hover readout.
  - *3D cloud*: all depth images projected into the drone's body frame using the device's calibration.
  - *Raw data*: count, rate, frame index and time stamp per data type, plus decoded fields and a hex dump of the raw C structs.
  - *Log*: SDK calls, warnings and errors.
- **Display**: depth color map (turbo/jet/…), automatic or fixed distance range with a color legend,
  and a depth noise filter (speckle removal, 3×3 median, temporal smoothing). The filter only affects the display.
- **Exposure**: auto (AEC with a target brightness) or constant exposure time per sensor.
- **Record**: everything that arrives is saved to `recordings/*.grec` and can be played back at 0.25–4× speed.
  `tools\analyze_recording.py` summarizes recordings (rates, gaps, valid depth, saturated cameras etc.).
- **Snapshot**: saves PNG, depth as `.npy` (meters, float32), a `.ply` point cloud and `.json` telemetry in `captures/`.
- **Read extra info**: calls exported but undocumented functions (serial number, firmware versions).

## Units and formats

| Data | Format from the SDK | Shown as |
|---|---|---|
| Greyscale | uint8, 320×240 | 0–255 |
| Depth | int16, meters × 128 | meters |
| Disparity | int16, pixels × 16 | pixels, and depth = f·b/d |
| Ultrasonic | int16 mm (−1 = invalid) + reliability | meters |
| Obstacle distance | uint16 cm | meters |
| Velocity | int16 mm/s, body frame | m/s |
| IMU | float m/s², quaternion w,x,y,z | m/s², roll/pitch/yaw ° |

Direction indices follow `e_vbus_index`: 0 = down (VBUS5), 1 = front, 2 = right, 3 = rear, 4 = left
(mounted as on the M100). In the 3D view the downward sensor's rotation about the vertical axis is a guess.

Guidance sends `frame_index` = 0 in every image; use `time_stamp` (ms) to order data in time.

## Languages

English is the default. Choose another language under *View → Language* (takes effect at the next
start) or on the command line:

```powershell
.venv\Scripts\python guidance_lab.py --lang sv
```

All UI text goes through `guidance.i18n.tr()`, with the English text as the message id.
Translations live in `guidance/locale/<code>.py`. To add a language:

1. Copy `guidance/locale/sv.py` to e.g. `guidance/locale/de.py` and translate the values (keep `{placeholders}`).
2. Add the language to `LANGUAGES` in `guidance/i18n.py`.
3. Run the tests. `tests/test_i18n.py` fails if a string is missing, unused, or has mismatched placeholders.
   `tools\i18n_messages.py --missing de` lists what is left.

New UI text: wrap it in `tr("...")`, or `N_("...")` for module-level constants that are translated where shown.

## Structure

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
tests/                       unit tests for the core and the translations
```

### Tests

```powershell
.venv\Scripts\python -m unittest discover -s tests -v
```
