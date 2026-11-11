# CRUSH API for Cloud Run. The same image runs the cleanup and reminder jobs:
#   python -m app.jobs.cleanup
#   python -m app.jobs.reminders
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /srv
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY app ./app
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin crush
USER crush

# Cloud Run sends traffic to $PORT inside the container. The service is reachable only
# through Cloud Run, and every route except /api/health requires a Firebase ID token.
# Access logs are off: Cloud Run already logs requests, and CRUSH keeps app logs free of activity.
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8080} --no-server-header --no-access-log"]
