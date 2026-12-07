# School House Quiz Buzzer System

Ethernet-connected game-show buzzer and quiz display system built for a Raspberry Pi server and three WT32-ETH01 ESP32 buzzer boxes (**Jerningham**, **Stobo**, and **Home**).

## Features
- **Sub-millisecond UDP Buzz Detection (`port 5005`):** First-buzz lockout with one-buzz-per-team tracking and `WRONG / REOPEN` support.
- **Hardware Button LED Sync:** Lights all active buzzers (`LED:1`) at the start of a question, keeps the buzzing team's LED solid on while turning the others off (`LED:0`), and updates remaining eligible teams on reopen.
- **Dual Web Displays:**
  - **Quizmaster Control Panel (`/`):** Touch-friendly controls, live score adjustment, automatic answer display, round switcher, and 3-clue progression.
  - **Contestant Display (`/contestant`):** Spoiler-free question view, round intro screen, team buzzer audio cues, and an animated 1st/2nd/3rd house-head leaderboard.
- **OTA Firmware Updates:** WT32-ETH01 buzzers support `ArduinoOTA` over Ethernet (`192.168.10.101`–`103`).

## 3D Printing
Download the STL files from the CAD folder, print three in different colours of filament. I used Red, Green and Yellow as these are the house colours.

## Arduino
Set up your Arduino system for ESP32
Download the firmware from here and upload to each ESP32 board - changing the team number!

## Quick Setup (Raspberry Pi)
1. Install dependencies:
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt


2. Add your house audio clips (jerningham.mp3, stobo.mp3, home.mp3) to static/audio/ and house portraits (jerningham.jpg, stobo.jpg, home.jpg) to static/images/.

3. Copy questions.example.json to questions.json and edit your rounds and questions.

4. Run manually or install quiz.service under /etc/systemd/system/:
   ```bash
  uvicorn server:app --host 0.0.0.0 --port 8000
