# Deutsch A1–B2 — German learning app

Memory cards (picture + word), reading, listening, writing, speaking, and Goethe/telc exam overview for A1–B2.

## Run locally
    pip install -r requirements.txt
    python app.py          # http://localhost:8000

## Run with Docker
    docker compose up -d

## Build on GitHub
Push to `main`. The workflow `.github/workflows/docker.yml` builds an image for amd64 and arm64 and pushes it to `ghcr.io/<you>/german-app`.

## Raspberry Pi
- Use a Pi 4 or 5 with a 64-bit OS (Raspberry Pi OS 64-bit). The arm64 image runs directly.
- Install Docker, then on the Pi: `docker compose up -d` (edit the image name in `docker-compose.yml` first).
- Open `http://<pi-ip>:8000` from any device on your network.
- The app is light (about 2 gunicorn workers, no database, no external calls).

## Adding content
Edit JSON files in `data/`. Each item has a `level` field (A1, A2, B1, B2). Vocab items use an emoji as the picture; you can change `emoji` to any short symbol.

## Notes
- Speech features (listening playback, speaking recognition) use the browser's built-in speech API. Chrome or Edge gives the best German voices and recognition.
- Writing feedback is rule-based (word count, required phrases). It is not a grammar checker.
- Exam info is a summary. Check goethe.de and telc.net for current formats and fees.
