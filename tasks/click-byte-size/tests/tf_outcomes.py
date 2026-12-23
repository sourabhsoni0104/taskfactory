"""pytest plugin: record one final outcome per test node id as JSON.

Enabled with ``-p tf_outcomes`` and ``TF_OUTCOMES=/path/out.json``. Outcomes are
``passed``, ``failed``, ``skipped``, ``xfailed``, ``xpassed`` or ``error``.
A failure in setup or teardown counts as ``error``. Collection errors are listed
under ``__collect_errors__`` so missing tests are never mistaken for passes.
"""

import json
import os

_results = {}
_collect_errors = []


def pytest_runtest_logreport(report):
    nodeid = report.nodeid
    prev = _results.get(nodeid)
    if report.when == "call":
        if hasattr(report, "wasxfail"):
            outcome = "xfailed" if report.skipped else "xpassed"
        else:
            outcome = report.outcome
        if prev != "error":
            _results[nodeid] = outcome
    else:
        if report.failed:
            _results[nodeid] = "error"
        elif report.skipped and report.when == "setup":
            _results[nodeid] = "xfailed" if hasattr(report, "wasxfail") else "skipped"
        elif nodeid not in _results and report.when == "setup":
            _results[nodeid] = "pending"


def pytest_collectreport(report):
    if report.failed:
        _collect_errors.append(report.nodeid or "<root>")


def pytest_sessionfinish(session, exitstatus):
    path = os.environ.get("TF_OUTCOMES")
    if not path:
        return
    data = {k: ("error" if v == "pending" else v) for k, v in _results.items()}
    with open(path, "w") as fh:
        json.dump({"results": data, "__collect_errors__": _collect_errors, "exitstatus": int(exitstatus)}, fh, indent=1)
