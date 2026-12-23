#!/bin/bash
# Harbor verifier entry point (runs from /app).
#
# Separate-verifier mode: this container is a fresh build of the base commit.
# The agent's work arrives as /logs/artifacts/agent.patch (captured by the
# [[verifier.collect]] hook in task.toml) and is applied here, so nothing the
# agent did to its own sandbox (installed packages, edited site-packages,
# deleted tests) can influence grading. In shared mode the changes are already
# present in /app and the patch step is skipped.
set -uo pipefail
mkdir -p /logs/verifier
cd /app

PATCH=/logs/artifacts/agent.patch
if [ -s "$PATCH" ]; then
  if git apply --check --whitespace=nowarn --binary "$PATCH" > /logs/verifier/apply.log 2>&1; then
    git apply --whitespace=nowarn --binary "$PATCH" >> /logs/verifier/apply.log 2>&1
    echo "applied agent patch ($(wc -l < "$PATCH") lines)"
  elif git apply --reverse --check --whitespace=nowarn --binary "$PATCH" >> /logs/verifier/apply.log 2>&1; then
    echo "agent changes already present (shared verifier)"
  else
    echo "agent patch does not apply to the base commit" | tee -a /logs/verifier/apply.log
    echo 0 > /logs/verifier/reward.txt
    exit 0
  fi
fi

python3 /tests/run_tests.py
status=$?
if [ ! -s /logs/verifier/reward.txt ]; then
  echo "verifier crashed (exit ${status}); no reward written" >&2
  exit 1
fi
exit 0
