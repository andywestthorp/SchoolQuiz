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

UDP_IP = "192.168.10.10"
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
clients = set()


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
    global current_question_index, current_clue_index, locked_out, winner, used_teams, show_round_intro
    if not questions:
        return
    current_question_index = max(0, min(len(questions) - 1, target_index))
    current_clue_index = 0
    locked_out = False
    winner = None
    show_round_intro = False
    used_teams.clear()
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
            margin-bottom: 16px;
            letter-spacing: 1px;
        }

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

        #question-container { background: #1a1a1a; border: 6px solid #444; border-radius: 20px; padding: 36px 40px; width: 90%; max-width: 1200px; margin: 20px auto; box-shadow: 0 0 40px rgba(0,0,0,0.8); }
        #q-text { font-size: 3.5rem; margin-bottom: 25px; line-height: 1.2; }
        #clue-box { font-size: 2.8rem; color: #ffe066; background: #222633; border: 3px solid #4d6fa3; border-radius: 14px; padding: 20px 28px; margin: 20px auto; width: 85%; display: none; }
        .options { font-size: 2.5rem; color: #ddd; margin: 15px 0; text-align: left; display: inline-block; width: 80%; background: #262626; padding: 15px 25px; border-radius: 12px; }
        
        #image-box { margin-bottom: 25px; }
        #q-image { max-height: 400px; border-radius: 15px; border: 3px solid #666; }
        #audio-box { margin-bottom: 25px; }
        audio { width: 50%; height: 50px; }

        #winner-box { font-size: 4.5rem; font-weight: bold; padding: 40px; border-radius: 25px; margin: 24px auto; width: 90%; max-width: 1200px; background: #1a1a1a; border: 8px solid #444; transition: all 0.2s ease-in-out; }
        .red { color: #fff; background: #cc0000 !important; border-color: #ff4444 !important; box-shadow: 0 0 60px rgba(255,68,68,0.8); }
        .yellow { color: #111; background: #ffbb33 !important; border-color: #ff8800 !important; box-shadow: 0 0 60px rgba(255,187,51,0.8); }
        .green { color: #fff; background: #007E33 !important; border-color: #00C851 !important; box-shadow: 0 0 60px rgba(0,200,81,0.8); }
    </style>
</head>
<body>
    <h1>CHRISTMAS HOUSE QUIZ</h1>
    <div id="round-banner">ROUND 1: GENERAL KNOWLEDGE</div>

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

            const showIntroNow = Boolean(data.show_round_intro);
            const showScoresNow = !showIntroNow && Boolean(data.show_scores);

            if (showIntroNow) {
                questionContainer.style.display = "none";
                winnerBox.style.display = "none";
                leaderboardView.style.display = "none";
                roundIntroView.style.display = "block";
            } else if (showScoresNow) {
                roundIntroView.style.display = "none";
                questionContainer.style.display = "none";
                winnerBox.style.display = "none";
                leaderboardView.style.display = "block";
                renderLeaderboard(data.scores, !wasShowingScores);
            } else {
                roundIntroView.style.display = "none";
                leaderboardView.style.display = "none";
                questionContainer.style.display = "block";
                winnerBox.style.display = "block";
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
        #q-image { max-height: 250px; border-radius: 10px; border: 2px solid #555; }
        #audio-box { margin-bottom: 15px; }
        audio { width: 60%; }

        #winner-box { font-size: 2.5rem; font-weight: bold; padding: 25px; border-radius: 20px; margin: 15px auto; width: 85%; background: #222; border: 6px solid #444; transition: all 0.2s ease-in-out; }
        .red { color: #fff; background: #cc0000 !important; border-color: #ff4444 !important; box-shadow: 0 0 30px rgba(255,68,68,0.6); }
        .yellow { color: #111; background: #ffbb33 !important; border-color: #ff8800 !important; box-shadow: 0 0 30px rgba(255,187,51,0.6); }
        .green { color: #fff; background: #007E33 !important; border-color: #00C851 !important; box-shadow: 0 0 30px rgba(0,200,81,0.6); }
        
        .controls { margin-top: 15px; display: flex; flex-wrap: wrap; justify-content: center; gap: 12px; }
        button.nav-btn { font-size: 2.6rem; padding: 14px 22px; cursor: pointer; background: #008CBA; color: white; border: none; border-radius: 10px; font-weight: bold; margin: 0; }
        button.nav-btn:hover { background: #007095; }
        .round-btn { background: #1f7a8c !important; }
        .round-btn:hover { background: #165b69 !important; }
        .intro-btn { background: #0288d1 !important; }
        .intro-btn:hover { background: #026aa7 !important; }
        .reset-btn { background: #d9534f !important; }
        .reset-btn:hover { background: #c9302c !important; }
        .reopen-btn { background: #e68a00 !important; color: #111 !important; }
        .reopen-btn:hover { background: #cc7a00 !important; }
        .clue-btn { background: #5a4fcf !important; }
        .clue-btn:hover { background: #483db3 !important; }
        .scores-btn { background: #8e44ad !important; }
        .scores-btn:hover { background: #732d91 !important; }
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
    <div id="round-indicator">Round 1/1: General Knowledge</div>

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
        <button class="nav-btn scores-btn" id="toggle-scores-btn" onclick="toggleScores()">SHOW SCORES</button>
        <button class="nav-btn clue-btn" id="next-clue-btn" style="display:none;" onclick="nextClue()">NEXT CLUE</button>
        <button class="nav-btn reopen-btn" onclick="reopenBuzz()">WRONG / REOPEN</button>
        <button class="nav-btn reset-btn" onclick="resetQuiz()">RESET ROUND</button>
        <button class="nav-btn" onclick="changeQuestion(1)">NEXT</button>
    </div>

    <script>
        const ws = new WebSocket("ws://" + location.host + "/ws");
        const roundIndicator = document.getElementById("round-indicator");
        const roundBtn = document.getElementById("round-btn");
        const toggleIntroBtn = document.getElementById("toggle-intro-btn");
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
            
            if (data.scores) {
                document.getElementById("score-1").innerText = data.scores[1];
                document.getElementById("score-2").innerText = data.scores[2];
                document.getElementById("score-3").innerText = data.scores[3];
            }

            toggleScoresBtn.innerText = data.show_scores ? "HIDE SCORES" : "SHOW SCORES";
            toggleIntroBtn.innerText = data.show_round_intro ? "HIDE INTRO" : "SHOW INTRO";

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


@app.post("/reset")
async def reset_round():
    global locked_out, winner, used_teams, current_clue_index
    locked_out = False
    winner = None
    used_teams.clear()
    current_clue_index = 0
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
    global show_scores, show_round_intro
    show_scores = not show_scores
    if show_scores:
        show_round_intro = False
    await broadcast_state()
    return {"status": "toggled", "show_scores": show_scores}


@app.post("/toggle_round_intro")
async def toggle_round_intro():
    global show_round_intro, show_scores
    show_round_intro = not show_round_intro
    if show_round_intro:
        show_scores = False
    await broadcast_state()
    return {"status": "toggled", "show_round_intro": show_round_intro}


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
    asyncio.create_task(udp_server())