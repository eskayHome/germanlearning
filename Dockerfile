FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt gunicorn
COPY app.py ./
COPY data ./data
COPY static ./static

RUN useradd -m appuser && mkdir -p /app/userdata && chown -R appuser:appuser /app/data /app/userdata
USER appuser
EXPOSE 8000
HEALTHCHECK CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/api/health')" || exit 1
CMD ["gunicorn", "-w", "2", "-b", "0.0.0.0:8000", "app:app"]
