# House Quiz System
import asyncio
import socket
import json
import os
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

app = FastAPI()

# Mount static files directory so images and audio can be served
app.mount("/static", StaticFiles(directory="static"), name="static")

# Select ip address:
# Pi Version
# UDP_IP = "192.168.10.10"
# Development on Chromebook
UDP_IP = os.getenv("QUIZ_UDP_IP", "0.0.0.0")

UDP_PORT = 5005

BUZZER_IPS = {
    1: "192.168.10.101",  # Jerningham
    2: "192.168.10.102",  # Stobo
    3: "192.168.10.103",  # Home
}

# Load Questions
QUESTIONS_FILE = "questions.json"
if os.path.exists(QUESTIONS_FILE):
    with open(QUESTIONS_FILE, "r") as f:
        questions = json.load(f)
else:
    questions = [
        {
            "id": 1,
            "round": "General Knowledge",
            "question": "Default Question: Ready?",
            "options": ["A) Yes", "B) No"],
            "answer": "A",
        }
    ]

current_question_index = 0
current_clue_index = 0
locked_out = False
winner = None
used_teams = set()
scores = {1: 0, 2: 0, 3: 0}  # Team 1: Jerningham, Team 2: Stobo, Team 3: Home
show_scores = False
show_round_intro = False
show_vu = False
vu_state = {
    "status": "Ready for the Christmas Sing & Clap Challenge!",
    "active_house": None,
    "seconds_left": None,
    "duration": 5,
    "live_pct": 0,
    "session_peak": 0,
    "house_peaks": {1: 0, 2: 0, 3: 0},
}

# Countdown buzzer state
timer_remaining: int | None = None
timer_running: bool = False
timer_expired: bool = False
timer_task: asyncio.Task | None = None

clients = set()


def get_question_timer_default(q: dict | None) -> int | None:
    if not q:
        return None
    raw = q.get("timer")
    if isinstance(raw, (int, float)) and raw > 0:
        return int(raw)
    return None


def get_question_round(q: dict | None) -> str:
    if not q:
        return "General Knowledge"
    r = q.get("round")
    if isinstance(r, str) and r.strip():
        return r.strip()
    return "General Knowledge"


def build_rounds_metadata():
    ordered_rounds = []
    round_starts = {}
    for idx, q in enumerate(questions):
        r_name = get_question_round(q)
        if r_name not in round_starts:
            ordered_rounds.append(r_name)
            round_starts[r_name] = idx
    return ordered_rounds, round_starts


def send_led_command(team_id: int, command: str):
    ip = BUZZER_IPS.get(team_id)
    if not ip:
        return
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.sendto(command.encode("utf-8"), (ip, UDP_PORT))
    except Exception as e:
        print(f"LED UDP error for team {team_id} ({command}): {e}")


def set_all_leds(command: str):
    for tid in BUZZER_IPS:
        send_led_command(tid, command)


def sync_leds_for_open_buzzers():
    """Turn LED on for teams not locked out; turn LED off for locked-out teams."""
    for tid in BUZZER_IPS:
        if tid in used_teams:
            send_led_command(tid, "LED:0")
        else:
            send_led_command(tid, "LED:1")


def set_leds_for_active_buzz(buzzing_team: int):
    """Keep the buzzing team's LED solid ON and turn the other two OFF until quizmaster acts."""
    for tid in BUZZER_IPS:
        if tid == buzzing_team:
            send_led_command(tid, "LED:1")
        else:
            send_led_command(tid, "LED:0")


def stop_timer_task():
    global timer_running, timer_task
    timer_running = False
    if timer_task and not timer_task.done():
        timer_task.cancel()
    timer_task = None


def prepare_timer_for_current_question(auto_start: bool = False):
    global timer_remaining, timer_running, timer_expired
    stop_timer_task()
    q = questions[current_question_index] if questions else None
    default_sec = get_question_timer_default(q)
    timer_remaining = default_sec
    timer_expired = False
    timer_running = False
    if auto_start and default_sec is not None:
        start_countdown_task(default_sec)


async def _countdown_loop(seconds: int):
    global timer_remaining, timer_running, timer_expired, locked_out
    timer_remaining = max(0, int(seconds))
    timer_expired = False
    timer_running = True
    await broadcast_state()

    try:
        while timer_running and timer_remaining is not None and timer_remaining > 0:
            await asyncio.sleep(1)
            if not timer_running:
                break
            timer_remaining = max(0, timer_remaining - 1)
            await broadcast_state()

        if timer_running and timer_remaining == 0:
            timer_running = False
            timer_expired = True
            locked_out = True
            set_all_leds("LED:0")
            await broadcast_state()
    except asyncio.CancelledError:
        pass


def start_countdown_task(seconds: int | None = None):
    global timer_remaining, timer_task
    stop_timer_task()
    if seconds is not None and seconds > 0:
        timer_remaining = int(seconds)
    elif timer_remaining is None or timer_remaining <= 0:
        timer_remaining = 15
    timer_task = asyncio.create_task(_countdown_loop(timer_remaining))


def get_state():
    q = questions[current_question_index] if questions else None
    active_clue = None
    total_clues = 0
    if q and isinstance(q.get("clues"), list) and len(q["clues"]) > 0:
        total_clues = len(q["clues"])
        safe_idx = max(0, min(total_clues - 1, current_clue_index))
        active_clue = q["clues"][safe_idx]

    ordered_rounds, round_starts = build_rounds_metadata()
    current_round = get_question_round(q)
    round_number = ordered_rounds.index(current_round) + 1 if current_round in ordered_rounds else 1

    return {
        "winner": winner,
        "locked_out": locked_out,
        "used_teams": sorted(list(used_teams)),
        "scores": scores,
        "show_scores": show_scores,
        "show_round_intro": show_round_intro,
        "show_vu": show_vu,
        "vu": vu_state,
        "timer_remaining": timer_remaining,
        "timer_running": timer_running,
        "timer_expired": timer_expired,
        "round": current_round,
        "round_number": round_number,
        "total_rounds": len(ordered_rounds),
        "rounds": ordered_rounds,
        "round_starts": round_starts,
        "question_index": current_question_index,
        "total_questions": len(questions),
        "current_question": q,
        "clue_index": current_clue_index,
        "total_clues": total_clues,
        "active_clue": active_clue,
    }


async def jump_to_question_index(target_index: int):
    global current_question_index, current_clue_index, locked_out, winner, used_teams, show_vu
    if not questions:
        return
    current_question_index = max(0, min(len(questions) - 1, target_index))
    current_clue_index = 0
    locked_out = False
    winner = None
    show_vu = False
    used_teams.clear()
    prepare_timer_for_current_question(auto_start=True)
    set_all_leds("LED:1")
    await broadcast_state()


# Contestant / Audience Display HTML
CONTESTANT_PAGE = """
<!DOCTYPE html>
<html>
<head>
    <title>Contestant Display</title>
    <style>
        body { font-family: Arial, sans-serif; text-align: center; background: #0a0a0a; color: #fff; margin: 0; padding: 36px; overflow-x: hidden; }
        h1 { font-size: 3rem; color: #00d2ff; margin-bottom: 10px; }
        #round-banner {
            display: inline-block;
            font-size: 2rem;
            font-weight: bold;
            color: #ffe066;
            background: #182234;
            border: 3px solid #3c5a8a;
            border-radius: 999px;
            padding: 8px 28px;
            margin-bottom: 14px;
            letter-spacing: 1px;
        }
        #countdown-display {
            display: none;
            margin: 8px auto 18px;
            padding: 10px 30px;
            border-radius: 16px;
            background: #1a2436;
            border: 4px solid #00d2ff;
            color: #7ef9a5;
            font-size: 2.8rem;
            font-weight: bold;
            letter-spacing: 2px;
            max-width: 540px;
        }
        #countdown-display.urgent {
            border-color: #ff9800;
            color: #ffe066;
            background: #33220a;
        }
        #countdown-display.expired {
            border-color: #ff4444;
            color: #fff;
            background: #b71c1c;
        }

        /* Embedded Christmas VU View on Contestant Display */
        #contestant-vu-view {
            display: none;
            width: 94%;
            max-width: 1220px;
            margin: 20px auto;
            background: radial-gradient(circle at top, #1d402f 0%, #0b1712 68%, #060c09 100%);
            border: 5px solid #c62828;
            border-radius: 26px;
            padding: 28px 34px 32px;
            box-shadow: 0 0 50px rgba(0, 0, 0, 0.85);
        }
        .vu-c-title {
            font-size: 3rem;
            font-weight: bold;
            color: #ffe066;
            margin: 0 0 14px;
            text-shadow: 0 0 24px rgba(255, 224, 102, 0.35);
        }
        .vu-c-banner {
            font-size: 2.1rem;
            font-weight: bold;
            padding: 12px 20px;
            border-radius: 14px;
            background: #172820;
            border: 2px solid #3c6b53;
            margin-bottom: 20px;
            color: #ffe066;
        }
        .vu-c-dial-section {
            display: flex;
            flex-wrap: wrap;
            align-items: center;
            justify-content: center;
            gap: 28px;
            margin: 8px auto 22px;
        }
        .vu-c-dial-box {
            width: 660px;
            max-width: 100%;
            background: linear-gradient(180deg, #fffdf5 0%, #f5ebd0 100%);
            border: 6px solid #8b6914;
            border-radius: 22px;
            padding: 14px 16px 10px;
            box-shadow: inset 0 0 28px rgba(139, 105, 20, 0.25), 0 10px 28px rgba(0, 0, 0, 0.6);
        }
        svg.vu-svg {
            width: 100%;
            height: auto;
            display: block;
            overflow: visible;
        }
        .scale-label {
            font-family: Arial, sans-serif;
            font-size: 14.5px;
            font-weight: bold;
            fill: #1b2620;
        }
        .scale-label.festive-mid { fill: #2e7d32; }
        .scale-label.festive-high { fill: #d84315; }
        .scale-label.festive-max { fill: #b71c1c; font-size: 13.5px; }
        .vu-title-text {
            font-family: Arial, sans-serif;
            font-size: 20px;
            font-weight: bold;
            letter-spacing: 3px;
            fill: #8b1e1e;
        }
        #qvu-needle, #qvu-peak-marker {
            transform-origin: 320px 285px;
            transform: rotate(-78deg);
            transition: transform 0.12s ease-out;
        }
        .vu-c-readout {
            background: #14221b;
            border: 3px solid #355445;
            border-radius: 18px;
            padding: 20px 26px;
            text-align: left;
            min-width: 270px;
        }
        .vu-c-label {
            font-size: 1.2rem;
            color: #a9cbb9;
            text-transform: uppercase;
            letter-spacing: 1px;
        }
        .vu-c-big-num {
            font-size: 3.6rem;
            font-weight: bold;
            color: #7ef9a5;
            margin: 4px 0 12px;
        }
        .vu-c-row {
            font-size: 1.65rem;
            margin: 8px 0;
            color: #fff;
        }
        .vu-c-zone {
            display: inline-block;
            margin-top: 8px;
            padding: 7px 16px;
            border-radius: 999px;
            background: #22382d;
            border: 2px solid #ffe066;
            color: #ffe066;
            font-size: 1.3rem;
            font-weight: bold;
        }
        .vu-c-houses {
            display: grid;
            grid-template-columns: repeat(3, 1fr);
            gap: 18px;
            margin-top: 10px;
        }
        .vu-c-card {
            background: #17241e;
            border: 4px solid #3c5549;
            border-radius: 16px;
            padding: 18px;
            transition: transform 0.2s ease, box-shadow 0.2s ease;
        }
        .vu-c-card.leader {
            border-color: #ffd700;
            box-shadow: 0 0 28px rgba(255, 215, 0, 0.4);
            transform: translateY(-4px);
        }
        .vu-c-card.singing-now {
            border-color: #ff5252;
            box-shadow: 0 0 28px rgba(255, 82, 82, 0.45);
        }
        .vu-c-hname { font-size: 1.9rem; font-weight: bold; margin-bottom: 6px; }
        .vh-1 .vu-c-hname { color: #ff5555; }
        .vh-2 .vu-c-hname { color: #ffbb33; }
        .vh-3 .vu-c-hname { color: #00e676; }
        .vu-c-hpeak { font-size: 2.8rem; font-weight: bold; color: #ffe066; }

        /* Dedicated Round Introduction View */
        #round-intro-view {
            display: none;
            width: 92%;
            max-width: 1200px;
            margin: 36px auto;
            padding: 64px 40px;
            background: radial-gradient(circle at top, #1f2d4d, #111622 72%);
            border: 6px solid #00d2ff;
            border-radius: 28px;
            box-shadow: 0 0 60px rgba(0, 210, 255, 0.3);
            animation: introZoomIn 0.45s cubic-bezier(0.22, 1, 0.36, 1);
        }
        #intro-round-label {
            font-size: 2.6rem;
            font-weight: bold;
            text-transform: uppercase;
            letter-spacing: 4px;
            color: #7ee8ff;
            margin-bottom: 18px;
        }
        #intro-round-title {
            font-size: 5rem;
            font-weight: bold;
            color: #ffe066;
            text-shadow: 0 6px 24px rgba(0, 0, 0, 0.65);
            margin-bottom: 24px;
            line-height: 1.15;
        }
        #intro-round-subtitle {
            font-size: 2.4rem;
            color: #dce6f7;
            margin-top: 10px;
        }
        @keyframes introZoomIn {
            0% { opacity: 0; transform: scale(0.92) translateY(20px); }
            100% { opacity: 1; transform: scale(1) translateY(0); }
        }

        /* Dedicated 1st / 2nd / 3rd Leaderboard View */
        #leaderboard-view {
            display: none;
            width: 92%;
            max-width: 1200px;
            margin: 24px auto;
            background: #14171f;
            border: 6px solid #384661;
            border-radius: 24px;
            padding: 40px 35px;
            box-shadow: 0 0 50px rgba(0, 0, 0, 0.85);
        }
        #leaderboard-title {
            font-size: 3.4rem;
            font-weight: bold;
            letter-spacing: 2px;
            color: #ffe066;
            margin-bottom: 35px;
        }
        .podium-row {
            display: flex;
            align-items: center;
            justify-content: space-between;
            background: #1f2430;
            border: 4px solid #444;
            border-radius: 18px;
            padding: 20px 32px;
            margin: 18px auto;
            opacity: 0;
            transform: translateY(35px) scale(0.96);
            transition: transform 0.55s cubic-bezier(0.22, 1, 0.36, 1), opacity 0.45s ease, box-shadow 0.4s ease;
        }
        .podium-row.show {
            opacity: 1;
            transform: translateY(0) scale(1);
        }
        .podium-row.rank-1 {
            border-color: #ffd700;
            background: linear-gradient(90deg, rgba(255, 215, 0, 0.18), #232734 45%);
            box-shadow: 0 0 35px rgba(255, 215, 0, 0.35);
            padding: 26px 36px;
        }
        .podium-row.rank-2 {
            border-color: #c0c0c0;
        }
        .podium-row.rank-3 {
            border-color: #cd7f32;
        }
        .podium-left {
            display: flex;
            align-items: center;
            gap: 24px;
        }
        .rank-badge {
            font-size: 2.6rem;
            font-weight: bold;
            min-width: 130px;
            padding: 10px 18px;
            border-radius: 12px;
            background: #2d3446;
            color: #fff;
        }
        .rank-1 .rank-badge {
            background: #ffd700;
            color: #111;
            animation: pulseGold 1.8s infinite ease-in-out;
        }
        .rank-2 .rank-badge {
            background: #cfd4dc;
            color: #111;
        }
        .rank-3 .rank-badge {
            background: #cd7f32;
            color: #111;
        }
        .house-avatar {
            width: 96px;
            height: 96px;
            border-radius: 50%;
            object-fit: cover;
            border: 4px solid #666;
            background: #222836;
            box-shadow: 0 6px 18px rgba(0, 0, 0, 0.55);
        }
        .team-1 .house-avatar { border-color: #ff5555; }
        .team-2 .house-avatar { border-color: #ffbb33; }
        .team-3 .house-avatar { border-color: #00e676; }
        .rank-1 .house-avatar {
            width: 112px;
            height: 112px;
            border-width: 5px;
            border-color: #ffd700;
        }
        .podium-row.show .house-avatar {
            animation: avatarPop 0.65s cubic-bezier(0.34, 1.56, 0.64, 1);
        }
        .podium-row.show.rank-1 .house-avatar {
            animation: avatarPop 0.65s cubic-bezier(0.34, 1.56, 0.64, 1), leaderBob 2.2s 0.65s infinite ease-in-out;
        }
        .team-name {
            font-size: 3.2rem;
            font-weight: bold;
        }
        .team-1 .team-name { color: #ff5555; }
        .team-2 .team-name { color: #ffbb33; }
        .team-3 .team-name { color: #00e676; }
        .team-score {
            font-size: 3.8rem;
            font-weight: bold;
            color: #fff;
            min-width: 110px;
            text-align: right;
        }

        @keyframes pulseGold {
            0%, 100% { transform: scale(1); }
            50% { transform: scale(1.06); }
        }
        @keyframes avatarPop {
            0% { transform: scale(0.5) rotate(-8deg); opacity: 0.2; }
            70% { transform: scale(1.12) rotate(4deg); opacity: 1; }
            100% { transform: scale(1) rotate(0deg); opacity: 1; }
        }
        @keyframes leaderBob {
            0%, 100% { transform: translateY(0) scale(1); }
            50% { transform: translateY(-8px) scale(1.04); }
        }

        #question-container { background: #1a1a1a; border: 6px solid #444; border-radius: 20px; padding: 32px 40px; width: 90%; max-width: 1200px; margin: 16px auto; box-shadow: 0 0 40px rgba(0,0,0,0.8); }
        #q-text { font-size: 3.3rem; margin-bottom: 22px; line-height: 1.2; }
        #clue-box { font-size: 2.8rem; color: #ffe066; background: #222633; border: 3px solid #4d6fa3; border-radius: 14px; padding: 20px 28px; margin: 20px auto; width: 85%; display: none; }
        .options { font-size: 2.5rem; color: #ddd; margin: 15px 0; text-align: left; display: inline-block; width: 80%; background: #262626; padding: 15px 25px; border-radius: 12px; }
        
        #image-box { margin-bottom: 22px; }
        #q-image { max-height: 430px; max-width: 90%; border-radius: 16px; border: 4px solid #777; }
        #audio-box { margin-bottom: 22px; }
        audio { width: 50%; height: 50px; }

        #winner-box { font-size: 4.2rem; font-weight: bold; padding: 34px; border-radius: 25px; margin: 20px auto; width: 90%; max-width: 1200px; background: #1a1a1a; border: 8px solid #444; transition: all 0.2s ease-in-out; }
        .red { color: #fff; background: #cc0000 !important; border-color: #ff4444 !important; box-shadow: 0 0 60px rgba(255,68,68,0.8); }
        .yellow { color: #111; background: #ffbb33 !important; border-color: #ff8800 !important; box-shadow: 0 0 60px rgba(255,187,51,0.8); }
        .green { color: #fff; background: #007E33 !important; border-color: #00C851 !important; box-shadow: 0 0 60px rgba(0,200,81,0.8); }
        .times-up { color: #fff; background: #9e1b1b !important; border-color: #ff5252 !important; }
    </style>
</head>
<body>
    <h1>CHRISTMAS HOUSE QUIZ</h1>
    <div id="round-banner">ROUND 1: GENERAL KNOWLEDGE</div>
    <div id="countdown-display">BUZZER CLOCK: 15s</div>

    <!-- Embedded Christmas VU Meter View -->
    <div id="contestant-vu-view">
        <div class="vu-c-title">CHRISTMAS SING &amp; CLAP CHALLENGE</div>
        <div class="vu-c-banner" id="qvu-banner">Waiting for challenge...</div>
        <div class="vu-c-dial-section">
            <div class="vu-c-dial-box">
                <svg class="vu-svg" viewBox="0 0 640 340" aria-label="Contestant Christmas VU Meter">
                    <path d="M 129.1 244.5 A 195 195 0 0 1 197.4 133.4" fill="none" stroke="#607d8b" stroke-width="22" />
                    <path d="M 197.4 133.4 A 195 195 0 0 1 320.0 90.0" fill="none" stroke="#2e7d32" stroke-width="22" />
                    <path d="M 320.0 90.0 A 195 195 0 0 1 442.6 133.4" fill="none" stroke="#fbc02d" stroke-width="22" />
                    <path d="M 442.6 133.4 A 195 195 0 0 1 510.9 244.5" fill="none" stroke="#d32f2f" stroke-width="22" />

                    <text x="112" y="226" text-anchor="end" class="scale-label">Bah Humbug</text>
                    <text x="178" y="114" text-anchor="end" class="scale-label festive-mid">Jingle Bells</text>
                    <text x="320" y="62" text-anchor="middle" class="scale-label festive-mid">Fa La La</text>
                    <text x="462" y="114" text-anchor="start" class="scale-label festive-high">Yo Ho Ho</text>
                    <text x="512" y="226" text-anchor="start" class="scale-label festive-max">Sleigh Bell Overload!</text>

                    <line x1="151.7" y1="249.8" x2="149.2" y2="250.3" stroke="#333" stroke-width="2.5" />
                    <line x1="211.7" y1="152.3" x2="209.7" y2="150.7" stroke="#333" stroke-width="2.5" />
                    <line x1="320.0" y1="113.0" x2="320.0" y2="110.5" stroke="#333" stroke-width="3" />
                    <line x1="428.3" y1="152.3" x2="430.3" y2="150.7" stroke="#333" stroke-width="2.5" />
                    <line x1="488.3" y1="249.8" x2="490.8" y2="250.3" stroke="#333" stroke-width="2.5" />

                    <text x="320" y="195" text-anchor="middle" class="vu-title-text">CHRISTMAS VU</text>

                    <g id="qvu-peak-marker">
                        <line x1="320" y1="285" x2="320" y2="108" stroke="#1565c0" stroke-width="2.5" stroke-dasharray="6,4" opacity="0.7" />
                        <polygon points="320,96 313,110 327,110" fill="#1565c0" />
                    </g>
                    <g id="qvu-needle">
                        <line x1="320" y1="295" x2="320" y2="100" stroke="#111" stroke-width="5" stroke-linecap="round" />
                        <line x1="320" y1="295" x2="320" y2="100" stroke="#c62828" stroke-width="2" stroke-linecap="round" />
                    </g>
                    <circle cx="320" cy="285" r="18" fill="#2b2b2b" stroke="#8b6914" stroke-width="4" />
                    <circle cx="320" cy="285" r="6" fill="#ffd54f" />
                </svg>
            </div>
            <div class="vu-c-readout">
                <div class="vu-c-label">Live Volume</div>
                <div class="vu-c-big-num" id="qvu-live">0%</div>
                <div class="vu-c-row">Peak: <strong id="qvu-peak">0%</strong></div>
                <div class="vu-c-row">Timer: <strong id="qvu-timer">--</strong></div>
                <div class="vu-c-zone" id="qvu-zone">Bah Humbug</div>
            </div>
        </div>
        <div class="vu-c-houses">
            <div class="vu-c-card vh-1" id="qvu-card-1">
                <div class="vu-c-hname">Jerningham</div>
                <div class="vu-c-hpeak" id="qvu-hpeak-1">0%</div>
            </div>
            <div class="vu-c-card vh-2" id="qvu-card-2">
                <div class="vu-c-hname">Stobo</div>
                <div class="vu-c-hpeak" id="qvu-hpeak-2">0%</div>
            </div>
            <div class="vu-c-card vh-3" id="qvu-card-3">
                <div class="vu-c-hname">Home</div>
                <div class="vu-c-hpeak" id="qvu-hpeak-3">0%</div>
            </div>
        </div>
    </div>

    <!-- Dedicated Round Intro View -->
    <div id="round-intro-view">
        <div id="intro-round-label">NEXT ROUND</div>
        <div id="intro-round-title">GENERAL KNOWLEDGE</div>
        <div id="intro-round-subtitle">Hands on buzzers — get ready!</div>
    </div>

    <!-- Full-screen Leaderboard View (replaces question while active) -->
    <div id="leaderboard-view">
        <div id="leaderboard-title">HOUSE LEADERBOARD</div>
        <div id="podium-list"></div>
    </div>
    
    <div id="question-container">
        <!-- Image Container -->
        <div id="image-box" style="display:none;">
            <img id="q-image" src="" alt="Question Image">
        </div>

        <!-- Audio Container -->
        <div id="audio-box" style="display:none;">
            <audio id="q-audio" controls></audio>
        </div>

        <div id="q-text">Waiting for quiz to start...</div>
        <div id="clue-box"></div>
        <div id="q-options-container"></div>
    </div>

    <div id="winner-box">READY FOR BUZZ...</div>
    <audio id="buzzer-audio" preload="auto"></audio>

    <script>
        const ws = new WebSocket("ws://" + location.host + "/ws");
        const roundBanner = document.getElementById("round-banner");
        const countdownDisplay = document.getElementById("countdown-display");
        const contestantVuView = document.getElementById("contestant-vu-view");
        const qvuBanner = document.getElementById("qvu-banner");
        const qvuNeedle = document.getElementById("qvu-needle");
        const qvuPeakMarker = document.getElementById("qvu-peak-marker");
        const qvuLive = document.getElementById("qvu-live");
        const qvuPeak = document.getElementById("qvu-peak");
        const qvuTimer = document.getElementById("qvu-timer");
        const qvuZone = document.getElementById("qvu-zone");
        const roundIntroView = document.getElementById("round-intro-view");
        const introRoundLabel = document.getElementById("intro-round-label");
        const introRoundTitle = document.getElementById("intro-round-title");
        const leaderboardView = document.getElementById("leaderboard-view");
        const podiumList = document.getElementById("podium-list");
        const questionContainer = document.getElementById("question-container");
        const winnerBox = document.getElementById("winner-box");
        const qText = document.getElementById("q-text");
        const clueBox = document.getElementById("clue-box");
        const qOptionsContainer = document.getElementById("q-options-container");
        const imageBox = document.getElementById("image-box");
        const qImage = document.getElementById("q-image");
        const audioBox = document.getElementById("audio-box");
        const qAudio = document.getElementById("q-audio");
        const buzzerAudio = document.getElementById("buzzer-audio");

        const teamMeta = {
            1: { name: "Jerningham", cls: "team-1", avatar: "/static/images/jerningham.jpg" },
            2: { name: "Stobo",      cls: "team-2", avatar: "/static/images/stobo.jpg" },
            3: { name: "Home",       cls: "team-3", avatar: "/static/images/home.jpg" }
        };

        const rankLabels = ["1st", "2nd", "3rd"];

        const buzzerSounds = {
            1: "/static/audio/jerningham.mp3",
            2: "/static/audio/stobo.mp3",
            3: "/static/audio/home.mp3"
        };

        let lastWinner = null;
        let wasShowingScores = false;

        function pctToAngle(pct) {
            const clamped = Math.max(0, Math.min(100, pct));
            return -78 + (clamped / 100) * 156;
        }

        function pctToZone(pct) {
            if (pct < 20) return "Bah Humbug";
            if (pct < 45) return "Jingle Bells";
            if (pct < 70) return "Fa La La";
            if (pct < 88) return "Yo Ho Ho";
            return "Sleigh Bell Overload!";
        }

        function renderContestantVu(vuObj) {
            const vu = vuObj || {};
            const live = Number(vu.live_pct || 0);
            const peak = Number(vu.session_peak || 0);
            const peaks = vu.house_peaks || { 1: 0, 2: 0, 3: 0 };

            qvuNeedle.style.transform = `rotate(${pctToAngle(live)}deg)`;
            qvuPeakMarker.style.transform = `rotate(${pctToAngle(peak)}deg)`;
            qvuLive.innerText = `${live}%`;
            qvuPeak.innerText = `${peak}%`;
            qvuZone.innerText = pctToZone(Math.max(live, peak));
            qvuTimer.innerText = (vu.seconds_left !== null && vu.seconds_left !== undefined) ? `${vu.seconds_left}s` : "--";
            qvuBanner.innerText = vu.status || "Ready for challenge...";

            let bestTeam = null;
            let bestVal = 0;
            [1, 2, 3].forEach(t => {
                const val = Number(peaks[t] || peaks[String(t)] || 0);
                document.getElementById(`qvu-hpeak-${t}`).innerText = `${val}%`;
                const card = document.getElementById(`qvu-card-${t}`);
                card.classList.remove("leader", "singing-now");
                if (Number(vu.active_house) === t) card.classList.add("singing-now");
                if (val > bestVal) { bestVal = val; bestTeam = t; }
            });
            if (bestTeam && bestVal > 0) {
                document.getElementById(`qvu-card-${bestTeam}`).classList.add("leader");
            }
        }

        function playBuzzerSound(teamId) {
            const soundUrl = buzzerSounds[teamId];
            if (!soundUrl) return;
            buzzerAudio.pause();
            buzzerAudio.src = soundUrl;
            buzzerAudio.currentTime = 0;
            buzzerAudio.play().catch(err => console.warn("Buzzer audio playback blocked:", err));
        }

        function renderLeaderboard(scoresObj, animateEntrance) {
            const entries = [1, 2, 3].map(id => ({
                id: id,
                name: teamMeta[id].name,
                cls: teamMeta[id].cls,
                avatar: teamMeta[id].avatar,
                score: (scoresObj && typeof scoresObj[id] === "number") ? scoresObj[id] : Number((scoresObj && scoresObj[id]) || 0)
            }));

            entries.sort((a, b) => (b.score - a.score) || (a.id - b.id));

            podiumList.innerHTML = entries.map((team, idx) => {
                const rankNum = idx + 1;
                return `
                    <div class="podium-row rank-${rankNum} ${team.cls}" id="podium-row-${idx}">
                        <div class="podium-left">
                            <div class="rank-badge">${rankLabels[idx]}</div>
                            <img class="house-avatar" src="${team.avatar}" alt="${team.name} House Head">
                            <div class="team-name">${team.name}</div>
                        </div>
                        <div class="team-score">${team.score}</div>
                    </div>
                `;
            }).join("");

            if (animateEntrance) {
                const revealOrder = [2, 1, 0];
                revealOrder.forEach((rowIdx, step) => {
                    const rowEl = document.getElementById(`podium-row-${rowIdx}`);
                    if (!rowEl) return;
                    setTimeout(() => {
                        rowEl.classList.add("show");
                    }, 120 + step * 260);
                });
            } else {
                entries.forEach((_, idx) => {
                    const rowEl = document.getElementById(`podium-row-${idx}`);
                    if (rowEl) rowEl.classList.add("show");
                });
            }
        }

        ws.onmessage = function(event) {
            const data = JSON.parse(event.data);

            const rName = data.round || "General Knowledge";
            const rNum = data.round_number || 1;
            const rTot = data.total_rounds || 1;
            roundBanner.innerText = `ROUND ${rNum}/${rTot}: ${rName.toUpperCase()}`;
            introRoundLabel.innerText = `ROUND ${rNum} OF ${rTot}`;
            introRoundTitle.innerText = rName.toUpperCase();

            const showVuNow = Boolean(data.show_vu);
            const showIntroNow = !showVuNow && Boolean(data.show_round_intro);
            const showScoresNow = !showVuNow && !showIntroNow && Boolean(data.show_scores);

            if (showVuNow) {
                questionContainer.style.display = "none";
                winnerBox.style.display = "none";
                countdownDisplay.style.display = "none";
                roundIntroView.style.display = "none";
                leaderboardView.style.display = "none";
                contestantVuView.style.display = "block";
                renderContestantVu(data.vu);
            } else if (showIntroNow) {
                contestantVuView.style.display = "none";
                questionContainer.style.display = "none";
                winnerBox.style.display = "none";
                countdownDisplay.style.display = "none";
                leaderboardView.style.display = "none";
                roundIntroView.style.display = "block";
            } else if (showScoresNow) {
                contestantVuView.style.display = "none";
                roundIntroView.style.display = "none";
                questionContainer.style.display = "none";
                winnerBox.style.display = "none";
                countdownDisplay.style.display = "none";
                leaderboardView.style.display = "block";
                renderLeaderboard(data.scores, !wasShowingScores);
            } else {
                contestantVuView.style.display = "none";
                roundIntroView.style.display = "none";
                leaderboardView.style.display = "none";
                questionContainer.style.display = "block";
                winnerBox.style.display = "block";

                if (data.timer_remaining !== null && data.timer_remaining !== undefined) {
                    countdownDisplay.style.display = "inline-block";
                    countdownDisplay.className = "";
                    if (data.timer_expired || data.timer_remaining === 0) {
                        countdownDisplay.innerText = "TIME'S UP!";
                        countdownDisplay.classList.add("expired");
                    } else if (data.timer_remaining <= 5) {
                        countdownDisplay.innerText = `BUZZER CLOCK: ${data.timer_remaining}s`;
                        countdownDisplay.classList.add("urgent");
                    } else {
                        countdownDisplay.innerText = `BUZZER CLOCK: ${data.timer_remaining}s`;
                    }
                } else {
                    countdownDisplay.style.display = "none";
                }
            }
            wasShowingScores = showScoresNow;
            
            if (data.current_question) {
                qText.innerText = data.current_question.question;
                qOptionsContainer.innerHTML = (data.current_question.options || []).map(opt => `<div class="options">${opt}</div>`).join('');

                if (data.active_clue) {
                    clueBox.innerText = `Clue ${data.clue_index + 1} of ${data.total_clues}: ${data.active_clue}`;
                    clueBox.style.display = "block";
                } else {
                    clueBox.innerText = "";
                    clueBox.style.display = "none";
                }

                if (data.current_question.image) {
                    qImage.src = data.current_question.image;
                    imageBox.style.display = "block";
                } else {
                    imageBox.style.display = "none";
                    qImage.src = "";
                }

                if (data.current_question.audio) {
                    if (qAudio.getAttribute("data-src") !== data.current_question.audio) {
                        qAudio.src = data.current_question.audio;
                        qAudio.setAttribute("data-src", data.current_question.audio);
                    }
                    audioBox.style.display = "block";
                } else {
                    audioBox.style.display = "none";
                    qAudio.pause();
                    qAudio.src = "";
                    qAudio.removeAttribute("data-src");
                }
            }

            if (data.winner && data.winner !== lastWinner) {
                playBuzzerSound(data.winner);
            }
            lastWinner = data.winner;

            winnerBox.className = "";
            if (data.winner === 1) {
                winnerBox.innerText = "JERNINGHAM BUZZED FIRST!";
                winnerBox.classList.add("red");
            } else if (data.winner === 2) {
                winnerBox.innerText = "STOBO TEAM BUZZED FIRST!";
                winnerBox.classList.add("yellow");
            } else if (data.winner === 3) {
                winnerBox.innerText = "HOME TEAM BUZZED FIRST!";
                winnerBox.classList.add("green");
            } else if (data.timer_expired) {
                winnerBox.innerText = "TIME'S UP — BUZZERS LOCKED!";
                winnerBox.classList.add("times-up");
            } else {
                winnerBox.innerText = "READY FOR BUZZ...";
            }
        };
    </script>
</body>
</html>
"""

# Quizmaster Control Dashboard HTML
HTML_PAGE = """
<!DOCTYPE html>
<html>
<head>
    <title>School Quiz Buzzer System - Control Panel</title>
    <style>
        body { font-family: Arial, sans-serif; text-align: center; background: #111; color: #fff; margin: 0; padding: 20px; }
        h1 { font-size: 3rem; margin-bottom: 5px; }
        #round-indicator {
            display: inline-block;
            font-size: 1.9rem;
            font-weight: bold;
            color: #ffe066;
            background: #1c2436;
            border: 2px solid #456291;
            border-radius: 10px;
            padding: 6px 20px;
            margin: 6px 0 10px;
        }
        #qm-timer-badge {
            display: inline-block;
            font-size: 1.9rem;
            font-weight: bold;
            color: #7ef9a5;
            background: #162820;
            border: 2px solid #3c765a;
            border-radius: 10px;
            padding: 6px 20px;
            margin: 6px 0 10px 12px;
        }
        #qm-timer-badge.expired {
            color: #fff;
            background: #9e1b1b;
            border-color: #ff5252;
        }
        
        #scoreboard { display: flex; justify-content: center; gap: 20px; margin: 15px auto; width: 90%; }
        .score-card { background: #222; border: 3px solid #444; border-radius: 12px; padding: 15px; flex: 1; font-size: 3rem; font-weight: bold; transition: opacity 0.2s ease; }
        .score-red { border-color: #ff4444; color: #ff4444; }
        .score-yellow { border-color: #ffbb33; color: #ffbb33; }
        .score-green { border-color: #00C851; color: #00C851; }
        .locked-out-team { opacity: 0.4; }
        .lock-status { font-size: 1.4rem; color: #ccc; margin-top: 6px; min-height: 1.8rem; }
        .score-controls { display: flex; align-items: center; justify-content: center; gap: 16px; margin-top: 10px; }
        .score-val { font-size: 2.4rem; min-width: 100px; text-align: center; color: #fff; line-height: 1; }
        .score-btn { background: #444; color: white; border: none; width: 75px; height: 75px; font-size: 2.2rem; line-height: 1; border-radius: 10px; cursor: pointer; display: inline-flex; align-items: center; justify-content: center; padding: 0; margin: 0; }
        .score-btn:hover { background: #666; }

        #question-container { background: #222; border: 4px solid #555; border-radius: 15px; padding: 20px; width: 85%; margin: 15px auto; }
        #q-text { font-size: 3rem; margin-bottom: 10px; }
        #clue-panel { font-size: 2.2rem; color: #ffe066; background: #1a2234; border: 2px solid #4d6fa3; border-radius: 10px; padding: 14px 20px; margin: 12px auto; display: none; }
        #q-answer { font-size: 2.2rem; color: #7CFC00; background: #172617; border: 2px solid #3c763d; border-radius: 10px; padding: 10px 18px; margin-top: 14px; display: none; }
        .options { font-size: 2.5rem; color: #aaa; margin: 8px 0; text-align: left; display: inline-block; }
        
        #image-box { margin-bottom: 15px; }
        #q-image { max-height: 260px; border-radius: 10px; border: 2px solid #555; }
        #audio-box { margin-bottom: 15px; }
        audio { width: 60%; }

        #winner-box { font-size: 2.5rem; font-weight: bold; padding: 25px; border-radius: 20px; margin: 15px auto; width: 85%; background: #222; border: 6px solid #444; transition: all 0.2s ease-in-out; }
        .red { color: #fff; background: #cc0000 !important; border-color: #ff4444 !important; box-shadow: 0 0 30px rgba(255,68,68,0.6); }
        .yellow { color: #111; background: #ffbb33 !important; border-color: #ff8800 !important; box-shadow: 0 0 30px rgba(255,187,51,0.6); }
        .green { color: #fff; background: #007E33 !important; border-color: #00C851 !important; box-shadow: 0 0 30px rgba(0,200,81,0.6); }
        .times-up { color: #fff; background: #9e1b1b !important; border-color: #ff5252 !important; }
        
        .controls { margin-top: 15px; display: flex; flex-wrap: wrap; justify-content: center; gap: 12px; }
        button.nav-btn { font-size: 2.2rem; padding: 12px 18px; cursor: pointer; background: #008CBA; color: white; border: none; border-radius: 10px; font-weight: bold; margin: 0; }
        button.nav-btn:hover { background: #007095; }
        .round-btn { background: #1f7a8c !important; }
        .round-btn:hover { background: #165b69 !important; }
        .intro-btn { background: #0288d1 !important; }
        .intro-btn:hover { background: #026aa7 !important; }
        .timer-btn { background: #00796b !important; }
        .timer-btn:hover { background: #005b4f !important; }
        .reset-btn { background: #d9534f !important; }
        .reset-btn:hover { background: #c9302c !important; }
        .reopen-btn { background: #e68a00 !important; color: #111 !important; }
        .reopen-btn:hover { background: #cc7a00 !important; }
        .clue-btn { background: #5a4fcf !important; }
        .clue-btn:hover { background: #483db3 !important; }
        .scores-btn { background: #8e44ad !important; }
        .scores-btn:hover { background: #732d91 !important; }
        .vu-toggle-btn { background: #2e7d32 !important; }
        .vu-toggle-btn:hover { background: #256628 !important; }
        .vu-link-btn {
            display: inline-flex;
            align-items: center;
            text-decoration: none;
            font-size: 1.9rem;
            padding: 12px 18px;
            background: #1b5e20;
            color: #fff;
            border-radius: 10px;
            font-weight: bold;
        }
        .vu-link-btn:hover { background: #144718; }
    </style>
    <style>
        #touch-marker {
            position: fixed;
            width: 36px;
            height: 36px;
            border: 3px solid #00d2ff;
            background: rgba(0, 210, 255, 0.25);
            border-radius: 50%;
            pointer-events: none;
            transform: translate(-50%, -50%);
            display: none;
            z-index: 9999;
        }
    </style>
    <div id="touch-marker"></div>
    <script>
        const touchMarker = document.getElementById("touch-marker");
        function showTouchMarker(x, y) {
            touchMarker.style.left = x + "px";
            touchMarker.style.top = y + "px";
            touchMarker.style.display = "block";
        }
        document.addEventListener("touchstart", (e) => {
            if (e.touches.length > 0) {
                showTouchMarker(e.touches[0].clientX, e.touches[0].clientY);
            }
        }, { passive: true });
        document.addEventListener("touchmove", (e) => {
            if (e.touches.length > 0) {
                showTouchMarker(e.touches[0].clientX, e.touches[0].clientY);
            }
        }, { passive: true });
    </script>
</head>
<body>
    <h1>Quizmaster Control Panel</h1>
    <div>
        <div id="round-indicator">Round 1/1: General Knowledge</div>
        <div id="qm-timer-badge" style="display:none;">Clock: --</div>
    </div>

    <div id="scoreboard">
        <div id="card-1" class="score-card score-red">
            Jerningham
            <div id="lock-1" class="lock-status"></div>
            <div class="score-controls">
                <button class="score-btn" onclick="updateScore(1, -1)">-</button>
                <span id="score-1" class="score-val">0</span>
                <button class="score-btn" onclick="updateScore(1, 1)">+</button>
            </div>
        </div>
        <div id="card-2" class="score-card score-yellow">
            Stobo
            <div id="lock-2" class="lock-status"></div>
            <div class="score-controls">
                <button class="score-btn" onclick="updateScore(2, -1)">-</button>
                <span id="score-2" class="score-val">0</span>
                <button class="score-btn" onclick="updateScore(2, 1)">+</button>
            </div>
        </div>
        <div id="card-3" class="score-card score-green">
            Home
            <div id="lock-3" class="lock-status"></div>
            <div class="score-controls">
                <button class="score-btn" onclick="updateScore(3, -1)">-</button>
                <span id="score-3" class="score-val">0</span>
                <button class="score-btn" onclick="updateScore(3, 1)">+</button>
            </div>
        </div>
    </div>
    
    <div id="question-container">
        <div id="q-counter" class="options">Question 1 of 3</div>
        
        <div id="image-box" style="display:none;">
            <img id="q-image" src="" alt="Question Image">
        </div>

        <div id="audio-box" style="display:none;">
            <audio id="q-audio" controls></audio>
        </div>

        <div id="q-text">Loading question...</div>
        <div id="clue-panel"></div>
        <div id="q-options" class="options"></div>
        <div id="q-answer"></div>
    </div>

    <div id="winner-box">READY FOR BUZZ...</div>
    <audio id="buzzer-audio" preload="auto"></audio>
    
    <div class="controls">
        <button class="nav-btn" onclick="changeQuestion(-1)">PREV</button>
        <button class="nav-btn round-btn" id="round-btn" onclick="nextRound()">ROUND: GENERAL</button>
        <button class="nav-btn intro-btn" id="toggle-intro-btn" onclick="toggleRoundIntro()">SHOW INTRO</button>
        <button class="nav-btn timer-btn" id="timer-btn" onclick="toggleTimer(15)">START 15S CLOCK</button>
        <button class="nav-btn scores-btn" id="toggle-scores-btn" onclick="toggleScores()">SHOW SCORES</button>
        <button class="nav-btn vu-toggle-btn" id="toggle-vu-btn" onclick="toggleVu()">SHOW VU</button>
        <a class="vu-link-btn" href="/vu" target="_blank">MIC / VU</a>
        <button class="nav-btn clue-btn" id="next-clue-btn" style="display:none;" onclick="nextClue()">NEXT CLUE</button>
        <button class="nav-btn reopen-btn" onclick="reopenBuzz()">WRONG / REOPEN</button>
        <button class="nav-btn reset-btn" onclick="resetQuiz()">RESET ROUND</button>
        <button class="nav-btn" onclick="changeQuestion(1)">NEXT</button>
    </div>

    <script>
        const ws = new WebSocket("ws://" + location.host + "/ws");
        const roundIndicator = document.getElementById("round-indicator");
        const qmTimerBadge = document.getElementById("qm-timer-badge");
        const timerBtn = document.getElementById("timer-btn");
        const roundBtn = document.getElementById("round-btn");
        const toggleIntroBtn = document.getElementById("toggle-intro-btn");
        const toggleVuBtn = document.getElementById("toggle-vu-btn");
        const winnerBox = document.getElementById("winner-box");
        const qCounter = document.getElementById("q-counter");
        const qText = document.getElementById("q-text");
        const cluePanel = document.getElementById("clue-panel");
        const nextClueBtn = document.getElementById("next-clue-btn");
        const qOptions = document.getElementById("q-options");
        const qAnswer = document.getElementById("q-answer");
        const toggleScoresBtn = document.getElementById("toggle-scores-btn");
        const imageBox = document.getElementById("image-box");
        const qImage = document.getElementById("q-image");
        const audioBox = document.getElementById("audio-box");
        const qAudio = document.getElementById("q-audio");
        const buzzerAudio = document.getElementById("buzzer-audio");

        const buzzerSounds = {
            1: "/static/audio/jerningham.mp3",
            2: "/static/audio/stobo.mp3",
            3: "/static/audio/home.mp3"
        };

        let lastWinner = null;

        function renderAnswer(answerText) {
            if (!answerText) {
                qAnswer.innerText = "";
                qAnswer.style.display = "none";
            } else {
                qAnswer.innerText = `ANSWER: ${answerText}`;
                qAnswer.style.display = "block";
            }
        }

        function toggleScores() {
            fetch('/toggle_scores', { method: 'POST' });
        }

        function toggleRoundIntro() {
            fetch('/toggle_round_intro', { method: 'POST' });
        }

        function toggleVu() {
            fetch('/toggle_vu', { method: 'POST' });
        }

        function toggleTimer(defaultSecs) {
            fetch(`/toggle_timer?seconds=${defaultSecs}`, { method: 'POST' });
        }

        function nextRound() {
            fetch('/next_round', { method: 'POST' });
        }

        function playBuzzerSound(teamId) {
            const soundUrl = buzzerSounds[teamId];
            if (!soundUrl) return;
            buzzerAudio.pause();
            buzzerAudio.src = soundUrl;
            buzzerAudio.currentTime = 0;
            buzzerAudio.play().catch(err => console.warn("Buzzer audio playback blocked:", err));
        }

        ws.onmessage = function(event) {
            const data = JSON.parse(event.data);

            const rName = data.round || "General Knowledge";
            const rNum = data.round_number || 1;
            const rTot = data.total_rounds || 1;
            roundIndicator.innerText = `Round ${rNum}/${rTot}: ${rName}`;
            roundBtn.innerText = `ROUND: ${rName.toUpperCase()}`;

            if (data.timer_remaining !== null && data.timer_remaining !== undefined) {
                qmTimerBadge.style.display = "inline-block";
                qmTimerBadge.className = data.timer_expired ? "expired" : "";
                qmTimerBadge.innerText = data.timer_expired
                    ? "Clock: TIME'S UP"
                    : `Clock: ${data.timer_remaining}s${data.timer_running ? "" : " (PAUSED)"}`;
            } else {
                qmTimerBadge.style.display = "none";
            }

            if (data.timer_running) {
                timerBtn.innerText = "PAUSE CLOCK";
            } else if (data.timer_expired) {
                timerBtn.innerText = "RESTART 15S";
            } else if (data.timer_remaining !== null && data.timer_remaining !== undefined) {
                timerBtn.innerText = "RESUME CLOCK";
            } else {
                timerBtn.innerText = "START 15S CLOCK";
            }
            
            if (data.scores) {
                document.getElementById("score-1").innerText = data.scores[1];
                document.getElementById("score-2").innerText = data.scores[2];
                document.getElementById("score-3").innerText = data.scores[3];
            }

            toggleScoresBtn.innerText = data.show_scores ? "HIDE SCORES" : "SHOW SCORES";
            toggleIntroBtn.innerText = data.show_round_intro ? "HIDE INTRO" : "SHOW INTRO";
            toggleVuBtn.innerText = data.show_vu ? "HIDE VU" : "SHOW VU";

            const used = new Set(data.used_teams || []);
            for (let t = 1; t <= 3; t++) {
                const card = document.getElementById(`card-${t}`);
                const lockLabel = document.getElementById(`lock-${t}`);
                const isLockedOut = used.has(t) && data.winner !== t;
                if (isLockedOut) {
                    card.classList.add("locked-out-team");
                    lockLabel.innerText = "LOCKED OUT";
                } else {
                    card.classList.remove("locked-out-team");
                    lockLabel.innerText = (data.winner === t) ? "ANSWERING..." : "";
                }
            }

            if (data.current_question) {
                qCounter.innerText = `Question ${data.question_index + 1} of ${data.total_questions}`;
                qText.innerText = data.current_question.question;
                qOptions.innerHTML = (data.current_question.options || []).map(opt => `<div>${opt}</div>`).join('');
                renderAnswer(data.current_question.answer || "");

                if (data.active_clue) {
                    cluePanel.innerText = `Clue ${data.clue_index + 1} of ${data.total_clues}: ${data.active_clue}`;
                    cluePanel.style.display = "block";
                    nextClueBtn.style.display = "inline-block";
                } else {
                    cluePanel.innerText = "";
                    cluePanel.style.display = "none";
                    nextClueBtn.style.display = "none";
                }

                if (data.current_question.image) {
                    qImage.src = data.current_question.image;
                    imageBox.style.display = "block";
                } else {
                    imageBox.style.display = "none";
                    qImage.src = "";
                }

                if (data.current_question.audio) {
                    if (qAudio.getAttribute("data-src") !== data.current_question.audio) {
                        qAudio.src = data.current_question.audio;
                        qAudio.setAttribute("data-src", data.current_question.audio);
                    }
                    audioBox.style.display = "block";
                } else {
                    audioBox.style.display = "none";
                    qAudio.pause();
                    qAudio.src = "";
                    qAudio.removeAttribute("data-src");
                }
            }

            if (data.winner && data.winner !== lastWinner) {
                playBuzzerSound(data.winner);
            }
            lastWinner = data.winner;

            winnerBox.className = "";
            if (data.winner === 1) {
                winnerBox.innerText = "JERNINGHAM BUZZED FIRST!";
                winnerBox.classList.add("red");
            } else if (data.winner === 2) {
                winnerBox.innerText = "STOBO BUZZED FIRST!";
                winnerBox.classList.add("yellow");
            } else if (data.winner === 3) {
                winnerBox.innerText = "HOME BUZZED FIRST!";
                winnerBox.classList.add("green");
            } else if (data.timer_expired) {
                winnerBox.innerText = "TIME'S UP — BUZZERS LOCKED!";
                winnerBox.classList.add("times-up");
            } else {
                winnerBox.innerText = "READY FOR BUZZ...";
            }
        };

        function resetQuiz() {
            fetch('/reset', { method: 'POST' });
        }

        function reopenBuzz() {
            fetch('/reopen_buzz', { method: 'POST' });
        }

        function nextClue() {
            fetch('/next_clue', { method: 'POST' });
        }

        function changeQuestion(direction) {
            fetch('/change_question?direction=' + direction, { method: 'POST' });
        }

        function updateScore(team, delta) {
            fetch(`/score?team=${team}&delta=${delta}`, { method: 'POST' });
        }
    </script>
</body>
</html>
"""

# Christmas Sing & Clap VU Meter Host HTML
VU_PAGE = """
<!DOCTYPE html>
<html>
<head>
    <title>Christmas House VU Meter</title>
    <style>
        * { box-sizing: border-box; }
        body {
            font-family: Arial, sans-serif;
            margin: 0;
            padding: 24px;
            text-align: center;
            color: #fff;
            background: radial-gradient(circle at top, #1d402f 0%, #0b1712 68%, #060c09 100%);
            min-height: 100vh;
            overflow-x: hidden;
        }
        h1 {
            font-size: 3rem;
            margin: 0 0 6px;
            color: #ffe066;
            text-shadow: 0 0 24px rgba(255, 224, 102, 0.35);
        }
        .subtitle {
            font-size: 1.35rem;
            color: #c8e6d5;
            margin-bottom: 18px;
        }
        .stage {
            max-width: 1140px;
            margin: 0 auto;
            background: rgba(15, 27, 21, 0.92);
            border: 4px solid #c62828;
            border-radius: 24px;
            padding: 24px 30px 30px;
            box-shadow: 0 0 45px rgba(0, 0, 0, 0.75);
        }
        .controls-bar {
            display: flex;
            flex-wrap: wrap;
            justify-content: center;
            gap: 12px;
            margin-bottom: 18px;
        }
        button, select, a.screen-link {
            font-size: 1.3rem;
            font-weight: bold;
            padding: 11px 18px;
            border-radius: 12px;
            border: 2px solid transparent;
            cursor: pointer;
            text-decoration: none;
            display: inline-flex;
            align-items: center;
        }
        select {
            background: #1f352b;
            color: #ffe066;
            border-color: #4d7c66;
        }
        .btn-mic { background: #2e7d32; color: #fff; }
        .btn-go { background: #c62828; color: #fff; }
        .btn-reset { background: #455a64; color: #fff; }
        .btn-award { background: #d4a017; color: #111; }
        .btn-back { background: #008CBA; color: #fff; }
        .screen-link { background: #1565c0; color: #fff; }
        button:hover, a.screen-link:hover { filter: brightness(1.12); }

        .active-banner {
            font-size: 1.85rem;
            font-weight: bold;
            padding: 12px 18px;
            border-radius: 14px;
            background: #172820;
            border: 2px solid #355e49;
            margin-bottom: 16px;
            color: #ffe066;
        }

        /* Semi-Circular VU Dial */
        .dial-section {
            display: flex;
            flex-wrap: wrap;
            align-items: center;
            justify-content: center;
            gap: 28px;
            margin: 8px auto 22px;
        }
        .dial-box {
            width: 660px;
            max-width: 100%;
            background: linear-gradient(180deg, #fffdf5 0%, #f5ebd0 100%);
            border: 6px solid #8b6914;
            border-radius: 22px;
            padding: 14px 16px 10px;
            box-shadow: inset 0 0 28px rgba(139, 105, 20, 0.25), 0 10px 28px rgba(0, 0, 0, 0.6);
            color: #1a1a1a;
        }
        svg.vu-svg {
            width: 100%;
            height: auto;
            display: block;
            overflow: visible;
        }
        .scale-label {
            font-family: Arial, sans-serif;
            font-size: 14.5px;
            font-weight: bold;
            fill: #1b2620;
        }
        .scale-label.festive-mid { fill: #2e7d32; }
        .scale-label.festive-high { fill: #d84315; }
        .scale-label.festive-max { fill: #b71c1c; font-size: 13.5px; }
        .vu-title-text {
            font-family: Arial, sans-serif;
            font-size: 20px;
            font-weight: bold;
            letter-spacing: 3px;
            fill: #8b1e1e;
        }
        #vu-needle {
            transform-origin: 320px 285px;
            transform: rotate(-78deg);
            transition: transform 0.12s ease-out;
        }
        #peak-marker {
            transform-origin: 320px 285px;
            transform: rotate(-78deg);
            transition: transform 0.12s ease-out;
        }

        .readout-panel {
            background: #14221b;
            border: 2px solid #355445;
            border-radius: 16px;
            padding: 18px 24px;
            text-align: left;
            min-width: 260px;
        }
        .readout-label {
            font-size: 1.2rem;
            color: #a9cbb9;
            text-transform: uppercase;
            letter-spacing: 1px;
        }
        .big-num {
            font-size: 3.3rem;
            font-weight: bold;
            color: #7ef9a5;
            margin: 4px 0 12px;
        }
        .readout-row {
            font-size: 1.55rem;
            margin: 8px 0;
            color: #fff;
        }
        .zone-pill {
            display: inline-block;
            margin-top: 8px;
            padding: 6px 14px;
            border-radius: 999px;
            background: #22382d;
            border: 2px solid #ffe066;
            color: #ffe066;
            font-size: 1.25rem;
            font-weight: bold;
        }

        /* House Comparison Cards */
        .houses-grid {
            display: grid;
            grid-template-columns: repeat(3, 1fr);
            gap: 18px;
            margin-top: 10px;
        }
        .house-card {
            background: #17241e;
            border: 3px solid #3c5549;
            border-radius: 16px;
            padding: 16px;
        }
        .house-card.leader {
            border-color: #ffd700;
            box-shadow: 0 0 24px rgba(255, 215, 0, 0.35);
            transform: translateY(-4px);
        }
        .h-name { font-size: 1.75rem; font-weight: bold; margin-bottom: 6px; }
        .h-1 .h-name { color: #ff5555; }
        .h-2 .h-name { color: #ffbb33; }
        .h-3 .h-name { color: #00e676; }
        .h-peak { font-size: 2.5rem; font-weight: bold; color: #ffe066; }
        .h-sub { font-size: 1.05rem; color: #b8cfc3; margin-top: 4px; }
    </style>
</head>
<body>
    <h1>CHRISTMAS SING &amp; CLAP VU METER</h1>
    <div class="subtitle">Festive Volume Challenge — Jerningham vs. Stobo vs. Home</div>

    <div class="stage">
        <div class="controls-bar">
            <button class="btn-back" onclick="backToMainScreen()">BACK TO QUIZ CONTROL</button>
            <button class="btn-mic" id="mic-btn" onclick="toggleMic()">ENABLE MICROPHONE</button>
            <select id="house-select">
                <option value="1">Jerningham (Red)</option>
                <option value="2">Stobo (Yellow)</option>
                <option value="3">Home (Green)</option>
            </select>
            <select id="duration-select">
                <option value="4">4s Burst</option>
                <option value="5" selected>5s Sing-Off</option>
                <option value="8">8s Anthem</option>
            </select>
            <button class="btn-go" onclick="startChallenge()">START HOUSE TURN</button>
            <button class="btn-award" onclick="awardWinner()">+10 PTS TO LOUDEST HOUSE</button>
            <button class="btn-reset" onclick="resetMeter()">RESET SCORES</button>
            <a class="screen-link" href="/vu/contestant" target="_blank">CONTESTANT SCREEN</a>
        </div>

        <div class="active-banner" id="status-banner">Enable microphone to test festive volume levels</div>

        <div class="dial-section">
            <div class="dial-box">
                <svg class="vu-svg" viewBox="0 0 640 340" aria-label="Christmas Semi-Circular VU Meter">
                    <path d="M 129.1 244.5 A 195 195 0 0 1 197.4 133.4" fill="none" stroke="#607d8b" stroke-width="22" stroke-linecap="butt" />
                    <path d="M 197.4 133.4 A 195 195 0 0 1 320.0 90.0" fill="none" stroke="#2e7d32" stroke-width="22" stroke-linecap="butt" />
                    <path d="M 320.0 90.0 A 195 195 0 0 1 442.6 133.4" fill="none" stroke="#fbc02d" stroke-width="22" stroke-linecap="butt" />
                    <path d="M 442.6 133.4 A 195 195 0 0 1 510.9 244.5" fill="none" stroke="#d32f2f" stroke-width="22" stroke-linecap="butt" />

                    <text x="112" y="226" text-anchor="end" class="scale-label">Bah Humbug</text>
                    <text x="178" y="114" text-anchor="end" class="scale-label festive-mid">Jingle Bells</text>
                    <text x="320" y="62" text-anchor="middle" class="scale-label festive-mid">Fa La La</text>
                    <text x="462" y="114" text-anchor="start" class="scale-label festive-high">Yo Ho Ho</text>
                    <text x="512" y="226" text-anchor="start" class="scale-label festive-max">Sleigh Bell Overload!</text>

                    <line x1="151.7" y1="249.8" x2="149.2" y2="250.3" stroke="#333" stroke-width="2.5" />
                    <line x1="211.7" y1="152.3" x2="209.7" y2="150.7" stroke="#333" stroke-width="2.5" />
                    <line x1="320.0" y1="113.0" x2="320.0" y2="110.5" stroke="#333" stroke-width="3" />
                    <line x1="428.3" y1="152.3" x2="430.3" y2="150.7" stroke="#333" stroke-width="2.5" />
                    <line x1="488.3" y1="249.8" x2="490.8" y2="250.3" stroke="#333" stroke-width="2.5" />

                    <text x="320" y="195" text-anchor="middle" class="vu-title-text">CHRISTMAS VU</text>

                    <g id="peak-marker">
                        <line x1="320" y1="285" x2="320" y2="108" stroke="#1565c0" stroke-width="2.5" stroke-dasharray="6,4" opacity="0.7" />
                        <polygon points="320,96 313,110 327,110" fill="#1565c0" />
                    </g>

                    <g id="vu-needle">
                        <line x1="320" y1="295" x2="320" y2="100" stroke="#111" stroke-width="5" stroke-linecap="round" />
                        <line x1="320" y1="295" x2="320" y2="100" stroke="#c62828" stroke-width="2" stroke-linecap="round" />
                    </g>

                    <circle cx="320" cy="285" r="18" fill="#2b2b2b" stroke="#8b6914" stroke-width="4" />
                    <circle cx="320" cy="285" r="6" fill="#ffd54f" />
                </svg>
            </div>

            <div class="readout-panel">
                <div class="readout-label">Live Volume</div>
                <div class="big-num" id="live-pct">0%</div>
                <div class="readout-row">Peak: <strong id="session-peak">0%</strong></div>
                <div class="readout-row">Timer: <strong id="timer-val">--</strong></div>
                <div class="zone-pill" id="zone-label">Bah Humbug</div>
            </div>
        </div>

        <div class="houses-grid">
            <div class="house-card h-1" id="hcard-1">
                <div class="h-name">Jerningham</div>
                <div class="h-peak" id="hpeak-1">0%</div>
                <div class="h-sub" id="hstatus-1">Waiting</div>
            </div>
            <div class="house-card h-2" id="hcard-2">
                <div class="h-name">Stobo</div>
                <div class="h-peak" id="hpeak-2">0%</div>
                <div class="h-sub" id="hstatus-2">Waiting</div>
            </div>
            <div class="house-card h-3" id="hcard-3">
                <div class="h-name">Home</div>
                <div class="h-peak" id="hpeak-3">0%</div>
                <div class="h-sub" id="hstatus-3">Waiting</div>
            </div>
        </div>
    </div>

    <script>
        let audioCtx = null;
        let analyser = null;
        let micStream = null;
        let rafId = null;

        let micActive = false;
        let currentLevel = 0;
        let sessionPeak = 0;
        let turnPeak = 0;
        let activeHouse = null;
        let turnTimer = null;
        let lastSync = 0;
        const housePeaks = { 1: 0, 2: 0, 3: 0 };

        const vuNeedle = document.getElementById("vu-needle");
        const peakMarker = document.getElementById("peak-marker");
        const livePct = document.getElementById("live-pct");
        const sessionPeakEl = document.getElementById("session-peak");
        const timerVal = document.getElementById("timer-val");
        const zoneLabel = document.getElementById("zone-label");
        const statusBanner = document.getElementById("status-banner");
        const micBtn = document.getElementById("mic-btn");

        const houseNames = { 1: "Jerningham", 2: "Stobo", 3: "Home" };

        async function backToMainScreen() {
            try {
                await fetch("/hide_vu", { method: "POST" });
            } catch (e) {}
            window.location.href = "/";
        }

        function pctToAngle(pct) {
            const clamped = Math.max(0, Math.min(100, pct));
            return -78 + (clamped / 100) * 156;
        }

        function pctToZone(pct) {
            if (pct < 20) return "Bah Humbug";
            if (pct < 45) return "Jingle Bells";
            if (pct < 70) return "Fa La La";
            if (pct < 88) return "Yo Ho Ho";
            return "Sleigh Bell Overload!";
        }

        function updateDialVisuals() {
            vuNeedle.style.transform = `rotate(${pctToAngle(currentLevel)}deg)`;
            peakMarker.style.transform = `rotate(${pctToAngle(sessionPeak)}deg)`;
            livePct.innerText = `${currentLevel}%`;
            sessionPeakEl.innerText = `${sessionPeak}%`;
            zoneLabel.innerText = pctToZone(currentLevel);
        }

        function syncVuState(force = false) {
            const now = Date.now();
            if (!force && now - lastSync < 110) return;
            lastSync = now;
            const parsedSec = parseInt(timerVal.innerText, 10);
            fetch("/vu_update", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    status: statusBanner.innerText,
                    active_house: activeHouse,
                    seconds_left: turnTimer && !Number.isNaN(parsedSec) ? parsedSec : null,
                    live_pct: currentLevel,
                    session_peak: sessionPeak,
                    house_peaks: housePeaks
                })
            }).catch(() => {});
        }

        async function toggleMic() {
            if (micActive) {
                if (rafId) cancelAnimationFrame(rafId);
                if (micStream) micStream.getTracks().forEach(t => t.stop());
                if (audioCtx) await audioCtx.close();
                micActive = false;
                micBtn.innerText = "ENABLE MICROPHONE";
                statusBanner.innerText = "Microphone paused";
                syncVuState(true);
                return;
            }

            try {
                micStream = await navigator.mediaDevices.getUserMedia({ audio: true, video: false });
                audioCtx = new (window.AudioContext || window.webkitAudioContext)();
                const source = audioCtx.createMediaStreamSource(micStream);
                analyser = audioCtx.createAnalyser();
                analyser.fftSize = 1024;
                analyser.smoothingTimeConstant = 0.88;
                source.connect(analyser);

                micActive = true;
                micBtn.innerText = "MIC ACTIVE (STOP)";
                statusBanner.innerText = "Ready! Pick a house and tap START HOUSE TURN";
                syncVuState(true);
                loopMeter();
            } catch (err) {
                statusBanner.innerText = "Microphone access blocked or unavailable: " + err.message;
                syncVuState(true);
            }
        }

        function loopMeter() {
            const dataArray = new Uint8Array(analyser.frequencyBinCount);
            analyser.getByteTimeDomainData(dataArray);

            let sumSquares = 0;
            for (let i = 0; i < dataArray.length; i++) {
                const norm = (dataArray[i] - 128) / 128;
                sumSquares += norm * norm;
            }
            const rms = Math.sqrt(sumSquares / dataArray.length);
            const pct = Math.min(100, Math.round(Math.pow(rms * 1.45, 1.15) * 100));

            if (pct > currentLevel) {
                currentLevel = Math.round(currentLevel + (pct - currentLevel) * 0.25);
                if (currentLevel === pct - 1) currentLevel = pct;
            } else {
                currentLevel = Math.max(0, Math.round(currentLevel - 1.8));
            }
            if (currentLevel > sessionPeak) sessionPeak = currentLevel;

            if (activeHouse !== null && currentLevel > turnPeak) {
                turnPeak = currentLevel;
                housePeaks[activeHouse] = Math.max(housePeaks[activeHouse], currentLevel);
                document.getElementById(`hpeak-${activeHouse}`).innerText = `${housePeaks[activeHouse]}%`;
                highlightLeader();
            }

            updateDialVisuals();
            syncVuState(false);
            rafId = requestAnimationFrame(loopMeter);
        }

        function highlightLeader() {
            let bestTeam = null;
            let bestScore = 0;
            [1, 2, 3].forEach(t => {
                document.getElementById(`hcard-${t}`).classList.remove("leader");
                if (housePeaks[t] > bestScore) {
                    bestScore = housePeaks[t];
                    bestTeam = t;
                }
            });
            if (bestTeam && bestScore > 0) {
                document.getElementById(`hcard-${bestTeam}`).classList.add("leader");
            }
        }

        function startChallenge() {
            if (!micActive) {
                statusBanner.innerText = "Please enable the microphone first!";
                syncVuState(true);
                return;
            }
            if (turnTimer) clearInterval(turnTimer);

            const teamId = Number(document.getElementById("house-select").value);
            let secondsLeft = Number(document.getElementById("duration-select").value);

            activeHouse = teamId;
            turnPeak = 0;
            sessionPeak = 0;
            document.getElementById(`hstatus-${teamId}`).innerText = "SINGING / CLAPPING NOW!";
            statusBanner.innerText = `${houseNames[teamId].toUpperCase()} — MAKE SOME NOISE!`;
            timerVal.innerText = `${secondsLeft}s`;
            syncVuState(true);

            turnTimer = setInterval(() => {
                secondsLeft -= 1;
                if (secondsLeft <= 0) {
                    clearInterval(turnTimer);
                    turnTimer = null;
                    timerVal.innerText = "DONE!";
                    document.getElementById(`hstatus-${teamId}`).innerText = `Peak: ${housePeaks[teamId]}%`;
                    statusBanner.innerText = `${houseNames[teamId]} finished with ${housePeaks[teamId]}%!`;
                    activeHouse = null;
                    const nextTeam = (teamId % 3) + 1;
                    document.getElementById("house-select").value = String(nextTeam);
                    syncVuState(true);
                } else {
                    timerVal.innerText = `${secondsLeft}s`;
                    syncVuState(true);
                }
            }, 1000);
        }

        function awardWinner() {
            let bestTeam = null;
            let bestScore = -1;
            [1, 2, 3].forEach(t => {
                if (housePeaks[t] > bestScore) {
                    bestScore = housePeaks[t];
                    bestTeam = t;
                }
            });
            if (!bestTeam || bestScore <= 0) {
                statusBanner.innerText = "No volume recorded yet to award points.";
                syncVuState(true);
                return;
            }
            fetch(`/score?team=${bestTeam}&delta=10`, { method: "POST" });
            statusBanner.innerText = `Awarded +10 points to ${houseNames[bestTeam]} (${bestScore}%)!`;
            syncVuState(true);
        }

        function resetMeter() {
            if (turnTimer) clearInterval(turnTimer);
            turnTimer = null;
            activeHouse = null;
            currentLevel = 0;
            sessionPeak = 0;
            turnPeak = 0;
            timerVal.innerText = "--";
            [1, 2, 3].forEach(t => {
                housePeaks[t] = 0;
                document.getElementById(`hpeak-${t}`).innerText = "0%";
                document.getElementById(`hstatus-${t}`).innerText = "Waiting";
                document.getElementById(`hcard-${t}`).classList.remove("leader");
            });
            updateDialVisuals();
            statusBanner.innerText = "Meter reset — ready for next sing-off!";
            syncVuState(true);
        }
    </script>
</body>
</html>
"""

# Christmas Sing & Clap VU Meter Contestant Screen HTML
VU_CONTESTANT_PAGE = """
<!DOCTYPE html>
<html>
<head>
    <title>Christmas VU Meter - Contestant Screen</title>
    <style>
        * { box-sizing: border-box; }
        body {
            font-family: Arial, sans-serif;
            margin: 0;
            padding: 28px;
            text-align: center;
            color: #fff;
            background: radial-gradient(circle at top, #1d402f 0%, #0b1712 68%, #060c09 100%);
            min-height: 100vh;
            overflow-x: hidden;
        }
        h1 {
            font-size: 3.4rem;
            margin: 0 0 8px;
            color: #ffe066;
            text-shadow: 0 0 26px rgba(255, 224, 102, 0.4);
        }
        .subtitle {
            font-size: 1.5rem;
            color: #c8e6d5;
            margin-bottom: 20px;
        }
        .stage {
            max-width: 1220px;
            margin: 0 auto;
            background: rgba(15, 27, 21, 0.92);
            border: 5px solid #c62828;
            border-radius: 26px;
            padding: 28px 36px 34px;
            box-shadow: 0 0 50px rgba(0, 0, 0, 0.8);
        }
        .active-banner {
            font-size: 2.2rem;
            font-weight: bold;
            padding: 14px 22px;
            border-radius: 16px;
            background: #172820;
            border: 3px solid #3c6b53;
            margin-bottom: 22px;
            color: #ffe066;
        }
        .dial-section {
            display: flex;
            flex-wrap: wrap;
            align-items: center;
            justify-content: center;
            gap: 32px;
            margin: 10px auto 26px;
        }
        .dial-box {
            width: 680px;
            max-width: 100%;
            background: linear-gradient(180deg, #fffdf5 0%, #f5ebd0 100%);
            border: 6px solid #8b6914;
            border-radius: 22px;
            padding: 14px 16px 10px;
            box-shadow: inset 0 0 28px rgba(139, 105, 20, 0.25), 0 10px 28px rgba(0, 0, 0, 0.6);
        }
        svg.vu-svg {
            width: 100%;
            height: auto;
            display: block;
            overflow: visible;
        }
        .scale-label {
            font-family: Arial, sans-serif;
            font-size: 14.5px;
            font-weight: bold;
            fill: #1b2620;
        }
        .scale-label.festive-mid { fill: #2e7d32; }
        .scale-label.festive-high { fill: #d84315; }
        .scale-label.festive-max { fill: #b71c1c; font-size: 13.5px; }
        .vu-title-text {
            font-family: Arial, sans-serif;
            font-size: 20px;
            font-weight: bold;
            letter-spacing: 3px;
            fill: #8b1e1e;
        }
        #c-vu-needle, #c-peak-marker {
            transform-origin: 320px 285px;
            transform: rotate(-78deg);
            transition: transform 0.12s ease-out;
        }
        .readout-panel {
            background: #14221b;
            border: 3px solid #355445;
            border-radius: 18px;
            padding: 22px 28px;
            text-align: left;
            min-width: 280px;
        }
        .readout-label {
            font-size: 1.25rem;
            color: #a9cbb9;
            text-transform: uppercase;
            letter-spacing: 1px;
        }
        .big-num {
            font-size: 3.8rem;
            font-weight: bold;
            color: #7ef9a5;
            margin: 4px 0 14px;
        }
        .readout-row {
            font-size: 1.7rem;
            margin: 10px 0;
            color: #fff;
        }
        .zone-pill {
            display: inline-block;
            margin-top: 10px;
            padding: 8px 16px;
            border-radius: 999px;
            background: #22382d;
            border: 2px solid #ffe066;
            color: #ffe066;
            font-size: 1.35rem;
            font-weight: bold;
        }
        .houses-grid {
            display: grid;
            grid-template-columns: repeat(3, 1fr);
            gap: 20px;
            margin-top: 12px;
        }
        .house-card {
            background: #17241e;
            border: 4px solid #3c5549;
            border-radius: 18px;
            padding: 20px;
            transition: transform 0.2s ease, box-shadow 0.2s ease;
        }
        .house-card.leader {
            border-color: #ffd700;
            box-shadow: 0 0 28px rgba(255, 215, 0, 0.4);
            transform: translateY(-4px);
        }
        .house-card.singing-now {
            border-color: #ff5252;
            box-shadow: 0 0 28px rgba(255, 82, 82, 0.45);
        }
        .h-name { font-size: 2rem; font-weight: bold; margin-bottom: 8px; }
        .h-1 .h-name { color: #ff5555; }
        .h-2 .h-name { color: #ffbb33; }
        .h-3 .h-name { color: #00e676; }
        .h-peak { font-size: 3rem; font-weight: bold; color: #ffe066; }
    </style>
</head>
<body>
    <h1>CHRISTMAS SING &amp; CLAP CHALLENGE</h1>
    <div class="subtitle">Jerningham vs. Stobo vs. Home</div>

    <div class="stage">
        <div class="active-banner" id="c-status-banner">Waiting for challenge...</div>

        <div class="dial-section">
            <div class="dial-box">
                <svg class="vu-svg" viewBox="0 0 640 340" aria-label="Contestant Christmas VU Meter">
                    <path d="M 129.1 244.5 A 195 195 0 0 1 197.4 133.4" fill="none" stroke="#607d8b" stroke-width="22" />
                    <path d="M 197.4 133.4 A 195 195 0 0 1 320.0 90.0" fill="none" stroke="#2e7d32" stroke-width="22" />
                    <path d="M 320.0 90.0 A 195 195 0 0 1 442.6 133.4" fill="none" stroke="#fbc02d" stroke-width="22" />
                    <path d="M 442.6 133.4 A 195 195 0 0 1 510.9 244.5" fill="none" stroke="#d32f2f" stroke-width="22" />

                    <text x="112" y="226" text-anchor="end" class="scale-label">Bah Humbug</text>
                    <text x="178" y="114" text-anchor="end" class="scale-label festive-mid">Jingle Bells</text>
                    <text x="320" y="62" text-anchor="middle" class="scale-label festive-mid">Fa La La</text>
                    <text x="462" y="114" text-anchor="start" class="scale-label festive-high">Yo Ho Ho</text>
                    <text x="512" y="226" text-anchor="start" class="scale-label festive-max">Sleigh Bell Overload!</text>

                    <line x1="151.7" y1="249.8" x2="149.2" y2="250.3" stroke="#333" stroke-width="2.5" />
                    <line x1="211.7" y1="152.3" x2="209.7" y2="150.7" stroke="#333" stroke-width="2.5" />
                    <line x1="320.0" y1="113.0" x2="320.0" y2="110.5" stroke="#333" stroke-width="3" />
                    <line x1="428.3" y1="152.3" x2="430.3" y2="150.7" stroke="#333" stroke-width="2.5" />
                    <line x1="488.3" y1="249.8" x2="490.8" y2="250.3" stroke="#333" stroke-width="2.5" />

                    <text x="320" y="195" text-anchor="middle" class="vu-title-text">CHRISTMAS VU</text>

                    <g id="c-peak-marker">
                        <line x1="320" y1="285" x2="320" y2="108" stroke="#1565c0" stroke-width="2.5" stroke-dasharray="6,4" opacity="0.7" />
                        <polygon points="320,96 313,110 327,110" fill="#1565c0" />
                    </g>
                    <g id="c-vu-needle">
                        <line x1="320" y1="295" x2="320" y2="100" stroke="#111" stroke-width="5" stroke-linecap="round" />
                        <line x1="320" y1="295" x2="320" y2="100" stroke="#c62828" stroke-width="2" stroke-linecap="round" />
                    </g>
                    <circle cx="320" cy="285" r="18" fill="#2b2b2b" stroke="#8b6914" stroke-width="4" />
                    <circle cx="320" cy="285" r="6" fill="#ffd54f" />
                </svg>
            </div>

            <div class="readout-panel">
                <div class="readout-label">Live Volume</div>
                <div class="big-num" id="c-live-pct">0%</div>
                <div class="readout-row">Peak: <strong id="c-session-peak">0%</strong></div>
                <div class="readout-row">Timer: <strong id="c-timer-val">--</strong></div>
                <div class="zone-pill" id="c-zone-label">Bah Humbug</div>
            </div>
        </div>

        <div class="houses-grid">
            <div class="house-card h-1" id="c-hcard-1">
                <div class="h-name">Jerningham</div>
                <div class="h-peak" id="c-hpeak-1">0%</div>
            </div>
            <div class="house-card h-2" id="c-hcard-2">
                <div class="h-name">Stobo</div>
                <div class="h-peak" id="c-hpeak-2">0%</div>
            </div>
            <div class="house-card h-3" id="c-hcard-3">
                <div class="h-name">Home</div>
                <div class="h-peak" id="c-hpeak-3">0%</div>
            </div>
        </div>
    </div>

    <script>
        const ws = new WebSocket("ws://" + location.host + "/ws");
        const needle = document.getElementById("c-vu-needle");
        const peakMarker = document.getElementById("c-peak-marker");
        const livePctEl = document.getElementById("c-live-pct");
        const peakEl = document.getElementById("c-session-peak");
        const timerEl = document.getElementById("c-timer-val");
        const zoneEl = document.getElementById("c-zone-label");
        const bannerEl = document.getElementById("c-status-banner");

        function pctToAngle(pct) {
            const clamped = Math.max(0, Math.min(100, pct));
            return -78 + (clamped / 100) * 156;
        }

        function pctToZone(pct) {
            if (pct < 20) return "Bah Humbug";
            if (pct < 45) return "Jingle Bells";
            if (pct < 70) return "Fa La La";
            if (pct < 88) return "Yo Ho Ho";
            return "Sleigh Bell Overload!";
        }

        ws.onmessage = function(event) {
            const data = JSON.parse(event.data);
            const vu = data.vu || {};
            const live = Number(vu.live_pct || 0);
            const peak = Number(vu.session_peak || 0);
            const peaks = vu.house_peaks || { 1: 0, 2: 0, 3: 0 };

            needle.style.transform = `rotate(${pctToAngle(live)}deg)`;
            peakMarker.style.transform = `rotate(${pctToAngle(peak)}deg)`;
            livePctEl.innerText = `${live}%`;
            peakEl.innerText = `${peak}%`;
            zoneEl.innerText = pctToZone(Math.max(live, peak));
            timerEl.innerText = (vu.seconds_left !== null && vu.seconds_left !== undefined) ? `${vu.seconds_left}s` : "--";
            bannerEl.innerText = vu.status || "Ready for challenge...";

            let bestTeam = null;
            let bestVal = 0;
            [1, 2, 3].forEach(t => {
                const val = Number(peaks[t] || peaks[String(t)] || 0);
                document.getElementById(`c-hpeak-${t}`).innerText = `${val}%`;
                const card = document.getElementById(`c-hcard-${t}`);
                card.classList.remove("leader", "singing-now");
                if (Number(vu.active_house) === t) card.classList.add("singing-now");
                if (val > bestVal) { bestVal = val; bestTeam = t; }
            });
            if (bestTeam && bestVal > 0) {
                document.getElementById(`c-hcard-${bestTeam}`).classList.add("leader");
            }
        };
    </script>
</body>
</html>
"""


@app.get("/vu/contestant")
async def vu_contestant_view():
    return HTMLResponse(VU_CONTESTANT_PAGE)


@app.get("/vu")
async def vu_meter_view():
    return HTMLResponse(VU_PAGE)


@app.get("/contestant")
async def contestant_view():
    return HTMLResponse(CONTESTANT_PAGE)


@app.get("/")
async def get():
    return HTMLResponse(HTML_PAGE)


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await websocket.accept()
    clients.add(websocket)
    await websocket.send_json(get_state())
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        clients.remove(websocket)


async def broadcast_state():
    state = get_state()
    for client in list(clients):
        try:
            await client.send_json(state)
        except Exception:
            clients.remove(client)


@app.post("/vu_update")
async def vu_update(payload: dict):
    global vu_state
    for k in ("status", "active_house", "seconds_left", "duration", "live_pct", "session_peak"):
        if k in payload:
            vu_state[k] = payload[k]
    if "house_peaks" in payload and isinstance(payload["house_peaks"], dict):
        for tid in (1, 2, 3):
            if str(tid) in payload["house_peaks"]:
                vu_state["house_peaks"][tid] = payload["house_peaks"][str(tid)]
            elif tid in payload["house_peaks"]:
                vu_state["house_peaks"][tid] = payload["house_peaks"][tid]
    await broadcast_state()
    return {"status": "ok"}


@app.post("/toggle_timer")
async def toggle_timer(seconds: int = 15):
    global timer_running, timer_remaining, timer_expired, locked_out
    if timer_running:
        stop_timer_task()
        await broadcast_state()
        return {"status": "paused", "timer_remaining": timer_remaining}

    if timer_expired or timer_remaining is None or timer_remaining <= 0:
        locked_out = False
        timer_expired = False
        sync_leds_for_open_buzzers()
        start_countdown_task(seconds)
    else:
        start_countdown_task(timer_remaining)
    return {"status": "running", "timer_remaining": timer_remaining}


@app.post("/reset")
async def reset_round():
    global locked_out, winner, used_teams, current_clue_index
    locked_out = False
    winner = None
    used_teams.clear()
    current_clue_index = 0
    prepare_timer_for_current_question(auto_start=True)
    set_all_leds("LED:1")
    await broadcast_state()
    return {"status": "reset"}


@app.post("/reopen_buzz")
async def reopen_buzz():
    global locked_out, winner
    if winner is not None:
        used_teams.add(winner)
    locked_out = False
    winner = None
    sync_leds_for_open_buzzers()
    if not timer_expired and timer_remaining is not None and timer_remaining > 0:
        start_countdown_task(timer_remaining)
    else:
        await broadcast_state()
    return {"status": "reopened", "used_teams": sorted(list(used_teams))}


@app.post("/next_clue")
async def next_clue():
    global current_clue_index, locked_out, winner
    q = questions[current_question_index] if questions else None
    if q and isinstance(q.get("clues"), list) and len(q["clues"]) > 0:
        current_clue_index = min(len(q["clues"]) - 1, current_clue_index + 1)
    locked_out = False
    winner = None
    sync_leds_for_open_buzzers()
    await broadcast_state()
    return {"status": "next_clue", "clue_index": current_clue_index}


@app.post("/change_question")
async def change_question(direction: int):
    await jump_to_question_index(current_question_index + direction)
    return {"status": "changed", "index": current_question_index}


@app.post("/next_round")
async def next_round():
    ordered_rounds, round_starts = build_rounds_metadata()
    if not ordered_rounds:
        return {"status": "no_rounds"}
    current_q = questions[current_question_index] if questions else None
    current_r = get_question_round(current_q)
    curr_idx = ordered_rounds.index(current_r) if current_r in ordered_rounds else 0
    next_r = ordered_rounds[(curr_idx + 1) % len(ordered_rounds)]
    target_idx = round_starts[next_r]
    await jump_to_question_index(target_idx)
    return {"status": "round_changed", "round": next_r, "index": target_idx}


@app.post("/score")
async def update_score(team: int, delta: int):
    if team in scores:
        scores[team] += delta
        await broadcast_state()
    return {"status": "updated", "scores": scores}


@app.post("/toggle_scores")
async def toggle_scores():
    global show_scores, show_round_intro, show_vu
    show_scores = not show_scores
    if show_scores:
        show_round_intro = False
        show_vu = False
    await broadcast_state()
    return {"status": "toggled", "show_scores": show_scores}


@app.post("/toggle_round_intro")
async def toggle_round_intro():
    global show_round_intro, show_scores, show_vu
    show_round_intro = not show_round_intro
    if show_round_intro:
        show_scores = False
        show_vu = False
    await broadcast_state()
    return {"status": "toggled", "show_round_intro": show_round_intro}


@app.post("/toggle_vu")
async def toggle_vu():
    global show_vu, show_scores, show_round_intro
    show_vu = not show_vu
    if show_vu:
        show_scores = False
        show_round_intro = False
    await broadcast_state()
    return {"status": "toggled", "show_vu": show_vu}


@app.post("/hide_vu")
async def hide_vu():
    global show_vu, show_scores, show_round_intro
    show_vu = False
    show_scores = False
    show_round_intro = True
    await broadcast_state()
    return {"status": "hidden", "show_vu": show_vu, "show_round_intro": show_round_intro}


async def udp_server():
    global locked_out, winner
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind((UDP_IP, UDP_PORT))
    sock.setblocking(False)

    loop = asyncio.get_running_loop()
    while True:
        try:
            data, addr = await loop.sock_recvfrom(sock, 1024)
            message = data.decode("utf-8").strip()

            if "BUZZ:" in message:
                idx = message.find("BUZZ:")
                team_char = message[idx + 5]
                if team_char.isdigit():
                    team_id = int(team_char)

                    if not locked_out and team_id not in used_teams:
                        stop_timer_task()
                        used_teams.add(team_id)
                        locked_out = True
                        winner = team_id
                        set_leds_for_active_buzz(winner)
                        print(f"*** TEAM {winner} BUZZED FIRST! ***")
                        await broadcast_state()
        except Exception:
            await asyncio.sleep(0.01)


@app.on_event("startup")
async def startup_event():
    set_all_leds("LED:1")
    prepare_timer_for_current_question(auto_start=True)
    asyncio.create_task(udp_server())
