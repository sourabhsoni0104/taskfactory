# Container for running the task factory itself (not a task environment).
#
# The factory drives Docker (Harbor builds and runs task containers), so the
# host's Docker socket is mounted in. Mount the project at the SAME absolute
# path as on the host: Harbor and the factory bind-mount paths under it into
# task containers, and the host daemon resolves those paths on the host.
#
#   docker build -t taskfactory .
#   docker run --rm -it \
#     -v /var/run/docker.sock:/var/run/docker.sock \
#     -v "$PWD":"$PWD" -w "$PWD" \
#     --env-file .env \
#     taskfactory run -n 5
FROM python:3.12-slim-bookworm

RUN apt-get update \
    && apt-get install -y --no-install-recommends git ca-certificates less \
    && rm -rf /var/lib/apt/lists/*

# Docker CLI with the compose and buildx plugins (Harbor calls `docker compose`).
COPY --from=docker:29-cli /usr/local/bin/docker /usr/local/bin/docker
COPY --from=docker:29-cli /usr/local/libexec/docker/cli-plugins /usr/local/libexec/docker/cli-plugins

RUN pip install --no-cache-dir "harbor==0.25.*" \
    && git config --global --add safe.directory '*'

ENV HARBOR_BIN=/usr/local/bin/harbor \
    PYTHONUNBUFFERED=1

WORKDIR /factory
COPY taskfactory /factory/taskfactory
COPY config /factory/config
COPY pyproject.toml /factory/
RUN pip install --no-cache-dir -e /factory

ENTRYPOINT ["python", "-m", "taskfactory"]
CMD ["--help"]
