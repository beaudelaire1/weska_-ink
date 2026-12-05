# syntax=docker/dockerfile:1.7
ARG PYTHON_VERSION=3.13

# --- Build stage: install the locked, hash-checked dependencies into a virtualenv.
FROM python:${PYTHON_VERSION}-slim-bookworm AS build
ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1
RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH
COPY requirements.txt /tmp/requirements.txt
RUN pip install --require-hashes -r /tmp/requirements.txt

# --- Runtime stage: no compiler, no build cache, unprivileged user.
FROM python:${PYTHON_VERSION}-slim-bookworm AS runtime
ARG WESKA_RELEASE=dev
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH=/opt/venv/bin:$PATH \
    DJANGO_DEBUG=False \
    WESKA_RELEASE=${WESKA_RELEASE}
RUN groupadd --system --gid 10001 weska \
    && useradd --system --uid 10001 --gid weska --home-dir /app --no-create-home --shell /usr/sbin/nologin weska
WORKDIR /app
COPY --from=build /opt/venv /opt/venv
COPY . .
# /app/media is not empty on purpose: Docker only copies a directory's ownership into a new
# named volume when the directory has content, and the web user must be able to write uploads.
# Static files are collected at build time so every container serves the same hashed assets.
# The throwaway key only satisfies the settings check; it is never used at runtime.
RUN DJANGO_SECRET_KEY=collectstatic-build-only-key python manage.py collectstatic --noinput \
    && mkdir -p /app/media \
    && touch /app/media/.keep \
    && chown -R weska:weska /app/media
USER weska
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "docker/healthcheck.py"]
# Migrations are applied by the separate one-shot "migrate" service, not by every web container.
CMD ["gunicorn", "config.wsgi:application", "--config", "docker/gunicorn.conf.py"]
