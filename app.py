"""German A1-B2 learning app (Goethe / telc style practice).

Flask serves a small JSON API and the static single-page frontend.
Content lives in ./data/*.json so you can extend it without touching code.
"""
import asyncio
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
import re
import secrets
import sqlite3
import tempfile
import threading
import time

from flask import Flask, Response, abort, jsonify, request, send_from_directory, session
from werkzeug.security import check_password_hash, generate_password_hash

try:
    import edge_tts
except ImportError:
    edge_tts = None

BASE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE, "data")
STATIC_DIR = os.path.join(BASE, "static")
STATE_DIR = os.environ.get("STATE_DIR") or (
    DATA_DIR if os.access(DATA_DIR, os.W_OK) else os.path.join(tempfile.gettempdir(), "germanlearning_state")
)
DB_PATH = os.environ.get("DB_PATH", os.path.join(STATE_DIR, "users.db"))

LEVELS = ["A1", "A2", "B1", "B2"]
SECTIONS = {"vocab", "reading", "listening", "writing", "speaking", "grammar", "exams", "mock_exams"}

app = Flask(__name__, static_folder=STATIC_DIR, static_url_path="")
app.permanent_session_lifetime = timedelta(days=30)
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = os.environ.get("SESSION_COOKIE_SECURE", "").lower() in ("1", "true", "yes")


def _load_secret_key():
    if os.environ.get("SECRET_KEY"):
        return os.environ["SECRET_KEY"]
    key_file = os.path.join(STATE_DIR, ".secret_key")
    if os.path.exists(key_file):
        with open(key_file, encoding="utf-8") as f:
            return f.read().strip()
    key = secrets.token_hex(32)
    os.makedirs(STATE_DIR, exist_ok=True)
    with open(key_file, "w", encoding="utf-8") as f:
        f.write(key)
    return key


app.secret_key = _load_secret_key()


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    with get_db() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE COLLATE NOCASE NOT NULL,
                avatar TEXT NOT NULL DEFAULT '🦊',
                pin_hash TEXT,
                xp INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS user_progress (
                user_id INTEGER NOT NULL,
                task_id TEXT NOT NULL,
                completed_at TEXT NOT NULL,
                PRIMARY KEY (user_id, task_id),
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            )
            """
        )


init_db()


def _user_payload(conn, user_id):
    row = conn.execute("SELECT id, username, avatar, xp FROM users WHERE id = ?", (user_id,)).fetchone()
    if not row:
        return None
    done_rows = conn.execute("SELECT task_id FROM user_progress WHERE user_id = ?", (user_id,)).fetchall()
    return {
        "id": row["id"],
        "username": row["username"],
        "avatar": row["avatar"],
        "xp": row["xp"],
        "done": [r["task_id"] for r in done_rows],
    }


def load(section):
    with open(os.path.join(DATA_DIR, f"{section}.json"), encoding="utf-8") as f:
        return json.load(f)


def load_with_extra(section):
    items = load(section)
    # Optional "<section>_extra.json" files are appended automatically.
    extra = os.path.join(DATA_DIR, f"{section}_extra.json")
    if os.path.exists(extra):
        with open(extra, encoding="utf-8") as f:
            items = items + json.load(f)
    return items


@app.get("/")
def index():
    return send_from_directory(STATIC_DIR, "home.html")


@app.get("/klasse7")
def klasse7_page():
    return send_from_directory(STATIC_DIR, "klasse7.html")


@app.get("/a1-b2")
def a1_b2():
    return send_from_directory(STATIC_DIR, "index.html")


@app.get("/api/klasse7")
def klasse7():
    return jsonify(load("klasse7"))


_AUTH_ATTEMPTS = {}


def _check_rate_limit(limit=10, window_seconds=60):
    ip = (request.headers.get("X-Forwarded-For") or request.remote_addr or "unknown").split(",")[0].strip()
    now = datetime.now(timezone.utc).timestamp()
    recent = [t for t in _AUTH_ATTEMPTS.get(ip, []) if now - t < window_seconds]
    if len(recent) >= limit:
        return False
    recent.append(now)
    _AUTH_ATTEMPTS[ip] = recent
    return True


@app.get("/api/me")
def me():
    uid = session.get("user_id")
    if not uid:
        return jsonify({"user": None})
    with get_db() as conn:
        user = _user_payload(conn, uid)
    if not user:
        session.clear()
        return jsonify({"user": None})
    return jsonify({"user": user})


@app.post("/api/register")
def register():
    if not _check_rate_limit():
        return jsonify({"error": "Zu viele Versuche. Bitte warte eine Minute."}), 429
    payload = request.get_json(silent=True) or {}
    username = str(payload.get("username", "")).strip()[:30]
    avatar = str(payload.get("avatar", "🦊")).strip()[:8] or "🦊"
    password = str(payload.get("password", ""))
    if len(username) < 2:
        return jsonify({"error": "Benutzername muss mindestens 2 Zeichen lang sein."}), 400
    if len(password) < 6:
        return jsonify({"error": "Passwort muss mindestens 6 Zeichen lang sein."}), 400

    pw_hash = generate_password_hash(password)
    now = datetime.now(timezone.utc).isoformat()
    with get_db() as conn:
        try:
            cur = conn.execute(
                "INSERT INTO users (username, avatar, pin_hash, xp, created_at) VALUES (?, ?, ?, 0, ?)",
                (username, avatar, pw_hash, now),
            )
            uid = cur.lastrowid
        except sqlite3.IntegrityError:
            return jsonify({"error": "Dieser Benutzername ist bereits vergeben."}), 409
        user = _user_payload(conn, uid)

    session.permanent = bool(payload.get("remember", True))
    session["user_id"] = uid
    return jsonify({"user": user}), 201


@app.post("/api/login")
def login():
    if not _check_rate_limit():
        return jsonify({"error": "Zu viele Versuche. Bitte warte eine Minute."}), 429
    payload = request.get_json(silent=True) or {}
    username = str(payload.get("username", "")).strip()
    password = str(payload.get("password", ""))
    if not username or not password:
        return jsonify({"error": "Bitte Benutzername und Passwort eingeben."}), 400
    with get_db() as conn:
        row = conn.execute("SELECT id, pin_hash FROM users WHERE username = ?", (username,)).fetchone()
        if not row or not row["pin_hash"] or not check_password_hash(row["pin_hash"], password):
            return jsonify({"error": "Benutzername oder Passwort ist falsch."}), 401
        user = _user_payload(conn, row["id"])

    session.permanent = bool(payload.get("remember", True))
    session["user_id"] = row["id"]
    return jsonify({"user": user})


@app.post("/api/logout")
def logout():
    session.clear()
    return jsonify({"ok": True})


@app.post("/api/progress")
def save_progress():
    uid = session.get("user_id")
    if not uid:
        return jsonify({"error": "Nicht angemeldet."}), 401
    payload = request.get_json(silent=True) or {}
    task_id = str(payload.get("task_id", "")).strip()[:64]
    xp_add = max(0, min(int(payload.get("xp", 0)), 100))
    if not task_id:
        return jsonify({"error": "task_id fehlt."}), 400

    now = datetime.now(timezone.utc).isoformat()
    with get_db() as conn:
        cur = conn.execute(
            "INSERT OR IGNORE INTO user_progress (user_id, task_id, completed_at) VALUES (?, ?, ?)",
            (uid, task_id, now),
        )
        if cur.rowcount > 0 and xp_add > 0:
            conn.execute("UPDATE users SET xp = xp + ? WHERE id = ?", (xp_add, uid))
        user = _user_payload(conn, uid)
    return jsonify({"user": user})


@app.get("/api/health")
def health():
    return {"status": "ok"}


@app.get("/api/levels")
def levels():
    return jsonify(load("levels"))


@app.get("/api/<section>")
def content(section):
    if section not in SECTIONS:
        abort(404)
    items = load_with_extra(section)
    level = request.args.get("level")
    if level:
        if level not in LEVELS:
            abort(400, description="unknown level")
        items = [i for i in items if i.get("level") == level]
    return jsonify(items)


@app.post("/api/check-writing")
def check_writing():
    """Lightweight, offline feedback: word count and required content points."""
    payload = request.get_json(silent=True) or {}
    text = str(payload.get("text", ""))[:5000]
    prompt_id = payload.get("id")
    writing_tasks = load_with_extra("writing") + [m["schreiben"] for m in load("mock_exams") if "schreiben" in m]
    task = next((w for w in writing_tasks if w.get("id") == prompt_id), None)
    if task is None:
        abort(404)

    words = re.findall(r"\w+", text, flags=re.UNICODE)
    lowered = text.lower()
    missing = [p for p in task.get("must_include", []) if p.lower() not in lowered]
    min_words = task.get("min_words", 20)
    tips = []
    if len(words) < min_words:
        tips.append(f"Write at least {min_words} words (you have {len(words)}).")
    if missing:
        tips.append("Cover these points: " + ", ".join(missing) + ".")
    if not re.search(r"\b(Sie|Ihnen|Ihr)\b", text) and task.get("formal"):
        tips.append("This task is formal: use 'Sie' and 'Ihnen'.")
    return jsonify(
        {
            "word_count": len(words),
            "min_words": min_words,
            "missing_points": missing,
            "passed": not tips,
            "tips": tips,
            "model_answer": task.get("model_answer", ""),
        }
    )


TTS_VOICES = {
    "katja": "de-DE-KatjaNeural",
    "conrad": "de-DE-ConradNeural",
    "amala": "de-DE-AmalaNeural",
}
TTS_CACHE_DIR = os.environ.get("TTS_CACHE_DIR", os.path.join(STATE_DIR, "tts_cache"))


async def _synth_edge_tts(text, voice, rate):
    communicate = edge_tts.Communicate(text, voice, rate=rate)
    chunks = []
    async for chunk in communicate.stream():
        if chunk["type"] == "audio":
            chunks.append(chunk["data"])
    return b"".join(chunks)


def _tts_cache_path(text, voice, rate):
    cache_key = hashlib.sha256(f"{voice}|{rate}|{text}".encode("utf-8")).hexdigest()
    return os.path.join(TTS_CACHE_DIR, f"{cache_key}.mp3")


def _write_cache_atomic(cache_path, audio_bytes):
    os.makedirs(TTS_CACHE_DIR, exist_ok=True)
    tmp_path = f"{cache_path}.{os.getpid()}.{threading.get_ident()}.tmp"
    with open(tmp_path, "wb") as f:
        f.write(audio_bytes)
    os.replace(tmp_path, cache_path)


def _collect_prewarm_items():
    items = []
    try:
        k7 = load("klasse7")
        for l in k7.get("listening", []):
            voice = TTS_VOICES.get(l.get("voice", "katja").lower(), TTS_VOICES["katja"])
            full_text = " ".join(s["text"] for s in l.get("script", [])).strip()[:1000]
            if full_text:
                items.append((full_text, voice, "+0%"))
                items.append((full_text, voice, "-15%"))
            fb = l.get("fill_blanks")
            if fb and fb.get("audio_text"):
                items.append((fb["audio_text"].strip()[:1000], voice, "-15%"))
        for r in k7.get("reading", []):
            full_text = " ".join(r.get("paragraphs", [])).strip()[:1000]
            if full_text:
                items.append((full_text, TTS_VOICES["katja"], "+0%"))
    except Exception:
        pass
    try:
        for l in load_with_extra("listening"):
            t = (l.get("transcript") or "").strip()[:1000]
            if t:
                items.append((t, TTS_VOICES["katja"], "+0%"))
                items.append((t, TTS_VOICES["katja"], "-15%"))
    except Exception:
        pass
    return items


def _prewarm_tts_worker():
    os.makedirs(TTS_CACHE_DIR, exist_ok=True)
    items = _collect_prewarm_items()
    loop = asyncio.new_event_loop()
    try:
        for text, voice, rate in items:
            cache_path = _tts_cache_path(text, voice, rate)
            if os.path.exists(cache_path):
                continue
            try:
                audio_bytes = loop.run_until_complete(asyncio.wait_for(_synth_edge_tts(text, voice, rate), timeout=8.0))
                if audio_bytes and not os.path.exists(cache_path):
                    _write_cache_atomic(cache_path, audio_bytes)
            except Exception:
                pass
            time.sleep(0.25)
    finally:
        loop.close()


if edge_tts is not None and os.environ.get("TTS_PREWARM", "1") != "0":
    threading.Thread(target=_prewarm_tts_worker, daemon=True, name="tts-prewarmer").start()


@app.get("/api/tts")
def tts():
    """Generate native-sounding German neural speech via edge-tts, cached on disk."""
    if edge_tts is None:
        abort(503, description="edge-tts not installed")
    text = (request.args.get("text") or "").strip()[:1000]
    if not text:
        abort(400, description="missing text")
    voice_key = request.args.get("voice", "katja").lower()
    voice = TTS_VOICES.get(voice_key, TTS_VOICES["katja"])
    slow = request.args.get("slow") == "1"
    rate = "-15%" if slow else "+0%"

    os.makedirs(TTS_CACHE_DIR, exist_ok=True)
    cache_path = _tts_cache_path(text, voice, rate)
    headers = {"Cache-Control": "public, max-age=86400"}
    if os.path.exists(cache_path):
        with open(cache_path, "rb") as f:
            return Response(f.read(), mimetype="audio/mpeg", headers=headers)

    try:
        audio_bytes = asyncio.run(asyncio.wait_for(_synth_edge_tts(text, voice, rate), timeout=6.0))
    except Exception:
        abort(502, description="tts generation failed")
    if not audio_bytes:
        abort(502, description="empty audio")
    _write_cache_atomic(cache_path, audio_bytes)
    return Response(audio_bytes, mimetype="audio/mpeg", headers=headers)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8000"))
    app.run(host="0.0.0.0", port=port)
