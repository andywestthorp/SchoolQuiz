# Bill of Materials (BOM) — School House Quiz Buzzer System

Hardware and network components required to run the Raspberry Pi quiz server (`192.168.10.10`) and three PoE-powered `WT32-ETH01` Ethernet buzzer stations (**Jerningham**, **Stobo**, and **Home**).

---

## 1. Compute, Networking & Displays

| Item | Qty | Role in System | Notes |
| :--- | :---: | :--- | :--- |
| **Raspberry Pi** (with microSD card & PSU) | 1 | Runs `server.py` (FastAPI, WebSocket, UDP on port `5005`) and serves `/static` assets | Configured on static IP `192.168.10.10` (managed via `systemd`) |
| **PoE Network Switch** (e.g., 5-port or 8-port 802.3af/at) | 1 | Connects the Pi and 3 buzzer units on the `192.168.10.x` LAN and supplies PoE power down each buzzer cable | Unmanaged PoE switch works out of the box with static IPs |
| **Cat5e / Cat6 Ethernet Patch Cables** | 4 | Links Pi (`1`) and the 3 PoE buzzer stations (`3`) to the PoE switch | Length chosen to suit room layout and table spacing |
| **Quizmaster Control Display** | 1 | Displays `/` control panel (scores, round switcher, clues, automatic answers, controls) | Touch/stylus display recommended |
| **Contestant / Audience Display** | 1 | Displays `/contestant` view (questions, round intros, animated 1st/2nd/3rd leaderboard) | Connected to the Pi's secondary display output |
| **Speaker / Sound System** | 1 | Plays per-team buzzer MP3 clips (`jerningham.mp3`, `stobo.mp3`, `home.mp3`) and question audio | Connected to the contestant display or Pi audio output |

---

## 2. Buzzer Stations (×3 Teams: Jerningham, Stobo, Home)

| Item | Qty | Role in System | Notes |
| :--- | :---: | :--- | :--- |
| **WT32-ETH01 (ESP32 + LAN8720 Ethernet)** | 3 | Reads button press (`GPIO 14`), sends `BUZZ:<1-3>`, receives `LED:1` / `LED:0` / `BLINK` on `GPIO 4` | Static IPs `.101` (Jerningham), `.102` (Stobo), `.103` (Home) on UDP port `5005`; supports Ethernet OTA |
| **Active PoE Splitter (48V to 5V DC + RJ45 Passthrough)** | 3 | Separates 5V power and Ethernet data from the PoE switch cable at each buzzer box | Inline splitter units (e.g., AliExpress 5V/2A PoE-to-DC/USB splitters wired to `5V` and `GND` on the WT32-ETH01) |
| **Arcade / Microswitch Pushbuttons** | 3 | Buzzer input wired active-low (`GPIO 14` to `GND` via `INPUT_PULLUP`) | Microswitch `NO` → `GPIO 14`, `COM` → `GND` |
| **Button / Indicator LEDs** | 3 | Shows open buzzers (`LED:1`), active buzzer (`LED:1`), and locked-out state (`LED:0`) | Driven on `GPIO 4` (via transistor/MOSFET or LED + current-limiting resistor) |
| **Current-Limiting Resistors** | 3+ | Protects LEDs and/or GPIO/transistor base | Value matched to LED forward voltage and supply rail |
| **USB-to-UART Serial Adapter (CP2102 / CH340)** | 1 | Initial wired firmware flashing on the bench | Only needed once before using `ArduinoOTA` over Ethernet |

---

## 3. Enclosures & Wiring Sundries

* **Project Enclosures (×3):** Houses each WT32-ETH01 board, internal PoE splitter (or panel-mount RJ45 pass-through), pushbutton, and LED.
* **Hookup Wire, Solder, Heat-Shrink & Terminals:** For reliable internal power (`5V`/`GND`), switch, and LED connections.
* **Panel Mounts / Cable Glands / Strain Relief:** Protects the incoming Ethernet cable and internal splitter connections against table movement.

---

## 4. Network & Pinout Quick Reference

| Station | Team | Static IP | UDP Port | Button Pin | LED Pin |
| :--- | :--- | :--- | :---: | :---: | :---: |
| **Server** | Raspberry Pi | `192.168.10.10` | `5005` | — | — |
| **Box 1** | Jerningham (Red) | `192.168.10.101` | `5005` | `GPIO 14` (`INPUT_PULLUP`) | `GPIO 4` |
| **Box 2** | Stobo (Yellow) | `192.168.10.102` | `5005` | `GPIO 14` (`INPUT_PULLUP`) | `GPIO 4` |
| **Box 3** | Home (Green) | `192.168.10.103` | `5005` | `GPIO 14` (`INPUT_PULLUP`) | `GPIO 4` |
