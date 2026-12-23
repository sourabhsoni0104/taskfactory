FROM {python_image}

ENV PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends git ca-certificates less \
    && rm -rf /var/lib/apt/lists/*

# {repo_name} at {base_ref} ({base_commit}). Only this commit is fetched, so no
# later upstream history is visible inside the environment.
WORKDIR /app
RUN git init -q . \
    && git remote add origin {repo_url} \
    && git fetch -q --depth 1 origin {base_commit} \
    && git checkout -q --detach FETCH_HEAD \
    && test "$(git rev-parse HEAD)" = "{base_commit}" \
    && git config --global user.email "taskfactory@example.invalid" \
    && git config --global user.name "taskfactory" \
    && git config --global --add safe.directory /app

RUN pip install -e . "pytest=={pytest_version}"

# Sanity check at build time: the regression suite passes at the base commit.
RUN python -m pytest -q -p no:cacheprovider {tests_dir} > /tmp/base-tests.log 2>&1 \
    || (tail -50 /tmp/base-tests.log && exit 1)
