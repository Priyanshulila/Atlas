FROM python:3.13-slim-trixie AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /srv
# pg_dump / pg_restore / psql. The major version must match the server (17).
RUN apt-get update \
 && apt-get install -y --no-install-recommends postgresql-client-17 \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --system --uid 10001 --no-create-home atlas
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY alembic.ini .
COPY alembic ./alembic
COPY app ./app

FROM base AS test
COPY requirements-dev.txt pytest.ini ./
RUN pip install -r requirements-dev.txt
COPY tests ./tests
USER atlas
CMD ["pytest", "-p", "no:cacheprovider"]

# The build worker needs git and the Docker client. It is a separate stage so the API image
# does not carry them. It runs as root only so it can use the Docker socket (see docs/CICD.md).
FROM base AS worker
RUN apt-get update \
 && apt-get install -y --no-install-recommends git ca-certificates docker-cli docker-buildx \
 && rm -rf /var/lib/apt/lists/* \
 && mkdir /work
CMD ["python", "-m", "app.worker"]

FROM base AS runtime
USER atlas
EXPOSE 8000
CMD ["sh", "-c", "python -m app.tools.init && exec uvicorn app.main:app --host 0.0.0.0 --port 8000"]
