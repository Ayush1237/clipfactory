import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path


def get_logger(data_dir: Path) -> logging.Logger:
    log = logging.getLogger("clipfactory")
    if log.handlers:
        return log
    log.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    (data_dir / "logs").mkdir(parents=True, exist_ok=True)
    fh = RotatingFileHandler(data_dir / "logs" / "clipfactory.log", maxBytes=5_000_000, backupCount=5)
    fh.setFormatter(fmt)
    sh = logging.StreamHandler()
    sh.setFormatter(fmt)
    from .redact import RedactFilter
    for h in (fh, sh):
        h.addFilter(RedactFilter())  # keys/tokens never reach the log file or the window
    log.addHandler(fh)
    log.addHandler(sh)
    return log
