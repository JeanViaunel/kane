# Kanè web service. Runs migrations, then the FastAPI app (which also runs the 7 PM summary scheduler).
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY kane ./kane
COPY migrations ./migrations

# Which commit this image was built from. update.sh passes it; the daily ops summary shows it, so a server that
# still runs old code is visible.
ARG KANE_COMMIT=unknown
ENV KANE_COMMIT=$KANE_COMMIT

RUN useradd --system --uid 10001 --no-create-home kane
USER kane

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4).status == 200 else 1)"

# Forwarded headers (the visitor's address and https) are believed only when they come from the proxy next to
# the app: Docker's private networks, where Caddy lives. Never '*': anyone who reached the port could set them.
ENV FORWARDED_ALLOW_IPS="127.0.0.1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16"

# One worker: kane/conversation.py keeps each seller's messages in order inside the process.
CMD ["sh", "-c", "python -m kane.migrate && exec uvicorn kane.main:app --host 0.0.0.0 --port 8000 --proxy-headers --workers 1"]
