"""German A1-B2 learning app (Goethe / telc style practice).

Flask serves a small JSON API and the static single-page frontend.
Content lives in ./data/*.json so you can extend it without touching code.
"""
import asyncio
import hashlib
import json
import os
import re
import tempfile

from flask import Flask, Response, abort, jsonify, request, send_from_directory

try:
    import edge_tts
except ImportError:
    edge_tts = None

BASE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE, "data")
STATIC_DIR = os.path.join(BASE, "static")

LEVELS = ["A1", "A2", "B1", "B2"]
SECTIONS = {"vocab", "reading", "listening", "writing", "speaking", "grammar", "exams", "mock_exams"}

app = Flask(__name__, static_folder=STATIC_DIR, static_url_path="")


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
    return send_from_directory(STATIC_DIR, "klasse7.html")


@app.get("/a1-b2")
def a1_b2():
    return send_from_directory(STATIC_DIR, "index.html")


@app.get("/api/klasse7")
def klasse7():
    return jsonify(load("klasse7"))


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
TTS_CACHE_DIR = os.path.join(tempfile.gettempdir(), "germanlearning_tts")


async def _synth_edge_tts(text, voice, rate):
    communicate = edge_tts.Communicate(text, voice, rate=rate)
    chunks = []
    async for chunk in communicate.stream():
        if chunk["type"] == "audio":
            chunks.append(chunk["data"])
    return b"".join(chunks)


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
    cache_key = hashlib.sha256(f"{voice}|{rate}|{text}".encode("utf-8")).hexdigest()
    cache_path = os.path.join(TTS_CACHE_DIR, f"{cache_key}.mp3")
    if os.path.exists(cache_path):
        with open(cache_path, "rb") as f:
            return Response(f.read(), mimetype="audio/mpeg")

    try:
        audio_bytes = asyncio.run(asyncio.wait_for(_synth_edge_tts(text, voice, rate), timeout=6.0))
    except Exception:
        abort(502, description="tts generation failed")
    if not audio_bytes:
        abort(502, description="empty audio")
    with open(cache_path, "wb") as f:
        f.write(audio_bytes)
    return Response(audio_bytes, mimetype="audio/mpeg")


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8000"))
    app.run(host="0.0.0.0", port=port)
