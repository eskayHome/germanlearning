"""German A1-B2 learning app (Goethe / telc style practice).

Flask serves a small JSON API and the static single-page frontend.
Content lives in ./data/*.json so you can extend it without touching code.
"""
import json
import os
import re

from flask import Flask, abort, jsonify, request, send_from_directory

BASE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE, "data")
STATIC_DIR = os.path.join(BASE, "static")

LEVELS = ["A1", "A2", "B1", "B2"]
SECTIONS = {"vocab", "reading", "listening", "writing", "speaking", "grammar", "exams"}

app = Flask(__name__, static_folder=STATIC_DIR, static_url_path="")


def load(section):
    with open(os.path.join(DATA_DIR, f"{section}.json"), encoding="utf-8") as f:
        return json.load(f)


@app.get("/")
def index():
    return send_from_directory(STATIC_DIR, "index.html")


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
    items = load(section)
    # Optional "<section>_extra.json" files are appended automatically.
    extra = os.path.join(DATA_DIR, f"{section}_extra.json")
    if os.path.exists(extra):
        with open(extra, encoding="utf-8") as f:
            items = items + json.load(f)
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
    task = next((w for w in load("writing") if w.get("id") == prompt_id), None)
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


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8000"))
    app.run(host="0.0.0.0", port=port)
