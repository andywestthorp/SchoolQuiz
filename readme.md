# School House Quiz Buzzer System

Ethernet-connected game-show buzzer and quiz display system built for a Raspberry Pi server and three PoE-powered **WT32-ETH01** ESP32 buzzer stations (**Jerningham**, **Stobo**, and **Home**)[cite: 12].

![3D-printed yellow, green, and red buzzer stations in front of the Quizmaster Control Panel](buzzers.jpg)[cite: 11]

---

## Features
- **Sub-Millisecond UDP Buzz Detection (`port 5005`):** First-buzz lockout with one-buzz-per-team tracking and `WRONG / REOPEN` support[cite: 12].
- **Hardware Button LED Sync:** Lights all active buzzers (`LED:1`) at the start of a question, keeps the buzzing team's LED solid on while turning the others off (`LED:0`), and updates remaining eligible teams on reopen[cite: 12].
- **Dual Web Displays:**
  - **Quizmaster Control Panel (`/`):** Touch-friendly controls, live score adjustment, automatic answer display, round switcher, and 3-clue mystery progression[cite: 12].
  - **Contestant Display (`/contestant`):** Spoiler-free question view, round intro screen, per-team buzzer audio cues, and an animated 1st/2nd/3rd house-head leaderboard[cite: 12].
- **Single-Cable PoE Buzzer Boxes:** Powered over Ethernet via inline 48V-to-5V PoE splitters—no extra wall plugs at the team tables[cite: 12].
- **OTA Firmware Updates:** WT32-ETH01 buzzers support `ArduinoOTA` over Ethernet (`192.168.10.101`–`103`)[cite: 12].

---

## Repository Structure

```text
house-quiz-buzzer/
├── README.md
├── BOM.md                      # Full Bill of Materials
├── buzzers.jpg                 # Hardware & Quizmaster Control Panel setup photo
├── requirements.txt            # Python dependencies
├── server.py                   # FastAPI WebSocket + UDP quiz server
├── questions.example.json      # Sample rounds, clues, and media schema
├── quiz.service                # systemd unit file for auto-start on boot
├── cad/                        # 3D-printable buzzer enclosure STL files
├── firmware/
│   └── wt32_eth01_buzzer/      # ESP32 Arduino sketch for WT32-ETH01
└── static/
    ├── audio/                  # Per-team buzzer MP3s (jerningham.mp3, stobo.mp3, home.mp3)
    └── images/                 # House-head portraits (jerningham.jpg, stobo.jpg, home.jpg)
```[cite: 11, 12]# School House Quiz Buzzer System

Ethernet-connected game-show buzzer and quiz display system built for a Raspberry Pi server and three PoE-powered **WT32-ETH01** ESP32 buzzer stations (**Jerningham**, **Stobo**, and **Home**)[cite: 12].

![3D-printed yellow, green, and red buzzer stations in front of the Quizmaster Control Panel](buzzers.jpg)[cite: 11]

---

## Features
- **Sub-Millisecond UDP Buzz Detection (`port 5005`):** First-buzz lockout with one-buzz-per-team tracking and `WRONG / REOPEN` support[cite: 12].
- **Hardware Button LED Sync:** Lights all active buzzers (`LED:1`) at the start of a question, keeps the buzzing team's LED solid on while turning the others off (`LED:0`), and updates remaining eligible teams on reopen[cite: 12].
- **Dual Web Displays:**
  - **Quizmaster Control Panel (`/`):** Touch-friendly controls, live score adjustment, automatic answer display, round switcher, and 3-clue mystery progression[cite: 12].
  - **Contestant Display (`/contestant`):** Spoiler-free question view, round intro screen, per-team buzzer audio cues, and an animated 1st/2nd/3rd house-head leaderboard[cite: 12].
- **Single-Cable PoE Buzzer Boxes:** Powered over Ethernet via inline 48V-to-5V PoE splitters—no extra wall plugs at the team tables[cite: 12].
- **OTA Firmware Updates:** WT32-ETH01 buzzers support `ArduinoOTA` over Ethernet (`192.168.10.101`–`103`)[cite: 12].

---

## Repository Structure

```text
house-quiz-buzzer/
├── README.md
├── BOM.md                      # Full Bill of Materials
├── buzzers.jpg                 # Hardware & Quizmaster Control Panel setup photo
├── requirements.txt            # Python dependencies
├── server.py                   # FastAPI WebSocket + UDP quiz server
├── questions.example.json      # Sample rounds, clues, and media schema
├── quiz.service                # systemd unit file for auto-start on boot
├── cad/                        # 3D-printable buzzer enclosure STL files
├── firmware/
│   └── wt32_eth01_buzzer/      # ESP32 Arduino sketch for WT32-ETH01
└── static/
    ├── audio/                  # Per-team buzzer MP3s (jerningham.mp3, stobo.mp3, home.mp3)
    └── images/                 # House-head portraits (jerningham.jpg, stobo.jpg, home.jpg)
```[cite: 11, 12]
