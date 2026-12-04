FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PORT=8000

WORKDIR /srv/app

# Dependencies first so code changes do not invalidate the (large) install layer.
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY app ./app
# The agent's skills (skills/<name>/SKILL.md). Without this folder read_skill finds nothing in the container.
COPY skills ./skills

# Run as an unprivileged user.
RUN useradd --create-home --uid 10001 agent && chown -R agent /srv/app
USER agent

EXPOSE 8000
# Liveness only (/health never needs secrets). Railway checks readiness itself through railway.json (/health/ready).
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
  CMD python -c "import os,sys,urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:' + os.environ.get('PORT', '8000') + '/health').status == 200 else 1)"

# Hosting platforms (Railway, Render, ...) give the port in $PORT. Secrets come from the environment (see .env.example), never from the image.
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
