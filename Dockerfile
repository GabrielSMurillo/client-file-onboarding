# The public demo: the app and a throwaway Postgres in one container.
# Every restart begins with an empty database, which is fine for synthetic data only.
FROM python:3.12-slim-trixie

COPY --from=ghcr.io/astral-sh/uv:0.11.16 /uv /usr/local/bin/uv

RUN mkdir -p /etc/postgresql-common \
    && echo "create_main_cluster = false" > /etc/postgresql-common/createcluster.conf \
    && apt-get update \
    && apt-get install -y --no-install-recommends postgresql-17 \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home demo \
    && install -d -o demo /srv/demo /srv/pgdata

ENV PATH="/srv/demo/.venv/bin:/usr/lib/postgresql/17/bin:$PATH" \
    PGDATA=/srv/pgdata \
    PGHOST=/tmp \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

USER demo
WORKDIR /srv/demo

COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-cache

# Creating the cluster now keeps cold starts short. Postgres listens on a Unix socket only.
RUN initdb --auth=trust --encoding=UTF8 --no-locale >/dev/null
COPY deploy/postgres.conf /tmp/postgres.conf
RUN cat /tmp/postgres.conf >> "$PGDATA/postgresql.conf"

COPY app ./app
COPY deploy/start.sh ./start.sh

EXPOSE 8080
CMD ["bash", "start.sh"]
