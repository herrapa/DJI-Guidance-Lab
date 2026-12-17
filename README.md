# Guidance Lab

Läser ut all data som DJI Guidance skickar över USB och visar den i ett GUI:
gråskalebilder (vänster/höger), djup- och disparitetsbilder från alla fem
sensorerna, ultraljud, fusionerat hinderavstånd, hastighet, IMU (acceleration +
attityd) och "motion" (global position och hastighet), plus ett 3D-punktmoln.

Byggt i **Python 3.9 + PySide6 (Qt) + pyqtgraph + numpy**. Kommunikationen sker via DJI:s officiella
SDK-DLL ([dji-sdk/Guidance-SDK](https://github.com/dji-sdk/Guidance-SDK), `lib/2010/x64/DJI_guidance.dll`,
kopierad till `vendor/`), som anropas med `ctypes`.

## 1. Drivrutin (en gång)

Guidance syns i Windows som `USB\VID_FFF0&PID_D009`, men saknar drivrutin.
SDK-DLL:en pratar med enheten via **libusb-win32** (`libusb0.dll` / `libusb0.sys`), så den
drivrutinen ska bindas till enheten:

1. Ladda ner **Zadig** från <https://zadig.akeo.ie/> och starta den (den ber om administratörsrättigheter).
2. *Options → List All Devices*, välj enheten med USB ID `FFF0 D009`.
3. Välj drivrutinen **libusb-win32** (inte WinUSB) och klicka *Install Driver* (eller *Replace Driver*).
4. Kontrollera att `C:\Windows\System32\libusb0.dll` finns efteråt.

Alternativ: DJI:s *Guidance Assistant* installerar en egen drivrutin av samma typ.

Guidance-kärnan behöver extern matning (den tar inte ström från USB). Det tar
några sekunder efter strömpåslag innan den svarar; `init_transfer` väntar upp till 20 s.

## 2. Starta

```powershell
.venv\Scripts\python guidance_lab.py
```

Simulatorn går att köra utan hårdvara:

```powershell
.venv\Scripts\python guidance_lab.py --sim
```

Ny maskin: `python -m venv .venv` och sedan `.venv\Scripts\pip install -r requirements.txt`.

## 3. Användning

- **Källa**: *Guidance (USB)*, *Simulator* eller *Uppspelning* av en tidigare inspelning (`.grec`).
- **Prenumeration**: kryssa i vilka bildströmmar du vill ha per riktning och klicka *Tillämpa*.
  USB-bandbredden räcker inte till allt. Djup/disparitet går bara för två riktningar åt gången,
  och med många bilder bör frekvensen sänkas (5/10/20 Hz). SDK-felkoder visas i loggen.
  *Använd konfigurationen sparad i enheten* låter Guidance Assistant-inställningarna styra.
- **Flikar**
  - *Bilder*: en ruta per ström. Håll musen över en ruta för att läsa djup (m), disparitet (px och m) eller intensitet i pixeln.
  - *Översikt*: vy ovanifrån med hinderavstånd per riktning (fyllda sektorer), ultraljud (streckade bågar) och höjd (stapel).
  - *Grafer*: tidsserier med hover-avläsning.
  - *3D-moln*: alla djupbilder projicerade till drönarens kroppsram med kalibreringen från enheten.
  - *Rådata*: antal, frekvens, frame index och tidsstämpel per datatyp, samt avkodade fält och hexdump av de råa C-strukturerna.
  - *Logg*: SDK-anrop, varningar och fel.
- **Exponering**: auto (AEC med målljusstyrka) eller konstant exponeringstid per sensor.
- **Spela in**: allt som kommer in sparas i `recordings/*.grec` och kan spelas upp i 0,25–4× hastighet.
- **Ögonblicksbild**: sparar PNG, djup som `.npy` (meter, float32), punktmoln `.ply` och telemetri `.json` i `captures/`.
- **Läs extra info**: anropar exporterade men odokumenterade funktioner (serienummer, firmwareversioner).

## Enheter och format

| Data | Format från SDK | Visas som |
|---|---|---|
| Gråskala | uint8, 320×240 | 0–255 |
| Djup | int16, meter × 128 | meter |
| Disparitet | int16, pixlar × 16 | pixlar, och djup = f·b/d |
| Ultraljud | int16 mm (−1 = ogiltig) + tillförlitlighet | meter |
| Hinderavstånd | uint16 cm | meter |
| Hastighet | int16 mm/s, kroppsram | m/s |
| IMU | float m/s², kvaternion w,x,y,z | m/s², roll/pitch/yaw ° |

Riktningsindex följer `e_vbus_index`: 0 = ned (VBUS5), 1 = fram, 2 = höger, 3 = bak, 4 = vänster
(monterat som på M100). I 3D-vyn är nedåtsensorns rotation kring vertikalaxeln en gissning.

## Struktur

```
guidance_lab.py          start
guidance/sdk.py          ctypes-bindning mot DJI_guidance.dll (MSVC-manglade namn)
guidance/events.py       datatyper och avkodning av C-strukturerna
guidance/sources.py      källor: SDK, simulator, uppspelning
guidance/recording.py    .grec-format
guidance/geometry.py     kameramontering, djup -> 3D
guidance/widgets.py      bildrutor, översikt, grafer, 3D, rådata
guidance/app.py          huvudfönstret
vendor/                  DJI_guidance.dll + DJI_guidance.h
```
