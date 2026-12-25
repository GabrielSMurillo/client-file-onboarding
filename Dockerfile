# Two images. "app" is what Cloud Run serves, with a hosted Postgres and Pub/Sub.
# "demo", the default, adds a throwaway Postgres so one command runs everything locally.
FROM python:3.12-slim-trixie AS app

COPY --from=ghcr.io/astral-sh/uv:0.11.16 /uv /usr/local/bin/uv

RUN useradd --create-home demo && install -d -o demo /srv/demo

ENV PATH="/srv/demo/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

USER demo
WORKDIR /srv/demo

COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-cache

COPY app ./app

EXPOSE 8080
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8080}"]


# Every restart begins with an empty database, which is fine for synthetic data only.
FROM app AS demo

USER root
RUN mkdir -p /etc/postgresql-common \
    && echo "create_main_cluster = false" > /etc/postgresql-common/createcluster.conf \
    && apt-get update \
    && apt-get install -y --no-install-recommends postgresql-17 \
    && rm -rf /var/lib/apt/lists/* \
    && install -d -o demo /srv/pgdata

ENV PATH="/usr/lib/postgresql/17/bin:$PATH" \
    PGDATA=/srv/pgdata \
    PGHOST=/tmp

USER demo

# Creating the cluster now keeps starts short. Postgres listens on a Unix socket only.
RUN initdb --auth=trust --encoding=UTF8 --no-locale >/dev/null
COPY deploy/postgres.conf /tmp/postgres.conf
RUN cat /tmp/postgres.conf >> "$PGDATA/postgresql.conf"

COPY deploy/start.sh ./start.sh

CMD ["bash", "start.sh"]
