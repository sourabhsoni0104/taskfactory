FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends git ca-certificates less \
    && rm -rf /var/lib/apt/lists/*

# pallets/click at 8.5.1 (cf19179e8e2fd54c601378cec9e0d21bb12b6fb1). Only this commit is fetched, so no
# later upstream history is visible inside the environment.
WORKDIR /app
RUN git init -q . \
    && git remote add origin https://github.com/pallets/click.git \
    && git fetch -q --depth 1 origin cf19179e8e2fd54c601378cec9e0d21bb12b6fb1 \
    && git checkout -q --detach FETCH_HEAD \
    && test "$(git rev-parse HEAD)" = "cf19179e8e2fd54c601378cec9e0d21bb12b6fb1" \
    && git config --global user.email "taskfactory@example.invalid" \
    && git config --global user.name "taskfactory" \
    && git config --global --add safe.directory /app

RUN pip install -e . "pytest==9.2.0"

# Sanity check at build time: the regression suite passes at the base commit.
RUN python -m pytest -q -p no:cacheprovider tests > /tmp/base-tests.log 2>&1 \
    || (tail -50 /tmp/base-tests.log && exit 1)
