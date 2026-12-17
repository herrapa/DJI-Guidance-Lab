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

![Images tab: greyscale, depth and disparity streams from two directions](docs/images/images.png)

*Screenshots are from the built-in simulator. More below under [Screenshots](#screenshots);
code structure and developer notes are in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).*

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

## Screenshots

**Overview** – obstacle distance per direction, ultrasonic range and height above ground.

![Overview tab](docs/images/overview.png)

**Plots** – ultrasonic, obstacle distance, velocity, acceleration, attitude and position over time.

![Plots tab](docs/images/plots.png)

**3D cloud** – the depth images projected into the drone's body frame.

![3D cloud tab](docs/images/cloud.png)

**Raw data** – rate and latest values per data type, with the decoded C struct and a hex dump.

![Raw data tab](docs/images/raw_data.png)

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

How to add a language is described in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#translations).

## For developers

Code structure, data flow, threads, tests and translations: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).
