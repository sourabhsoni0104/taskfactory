import logging
import os
import sys

log = logging.getLogger("taskfactory")


def setup_logging(verbose: bool = False, logfile: str | None = None) -> None:
    level = logging.DEBUG if verbose or os.environ.get("TF_DEBUG") else logging.INFO
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", "%H:%M:%S")
    log.setLevel(level)
    log.handlers.clear()
    h = logging.StreamHandler(sys.stderr)
    h.setFormatter(fmt)
    log.addHandler(h)
    if logfile:
        fh = logging.FileHandler(logfile)
        fh.setFormatter(fmt)
        fh.setLevel(logging.DEBUG)
        log.addHandler(fh)
