# Same Hamravesh/Darkube arrangement as AIN-2: build-time mirror args, Django + WhiteNoise,
# uvicorn on port 8000, unprivileged user, secrets only through environment variables.
ARG PYTHON_IMAGE=python:3.12-slim
FROM ${PYTHON_IMAGE}

ARG PIP_INDEX_URL=https://pypi.org/simple
ENV PIP_INDEX_URL=${PIP_INDEX_URL} \
    PIP_NO_CACHE_DIR=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DJANGO_SETTINGS_MODULE=personal_site.settings \
    VOICE_DB_PATH=/srv/storage/voice.db

WORKDIR /srv

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY manage.py ./
COPY personal_site ./personal_site
COPY page ./page
COPY app ./app
COPY static ./static
COPY prompts ./prompts
COPY data ./data
COPY eval ./eval
COPY scripts ./scripts

RUN python manage.py collectstatic --noinput

# SQLite lives here. On Hamravesh attach a persistent disk at /srv/storage, otherwise the
# list, calls and saved preferences are lost on every redeploy.
RUN useradd --system --no-create-home appuser \
    && mkdir -p /srv/storage /srv/eval_results \
    && chown -R appuser /srv/storage /srv/eval_results
USER appuser

EXPOSE 8000
# ONE worker on purpose: the daily scheduler thread and live-call sessions live in the process.
CMD ["uvicorn", "personal_site.asgi:application", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--proxy-headers", "--forwarded-allow-ips=*"]
