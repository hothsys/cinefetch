import logging
import logging.handlers
import os
import queue

from app import config, paths

_log_queue = queue.Queue(-1)
_initialized = False

LOG_PATH = os.path.join(paths.log_dir(), config.LOG_FILENAME)


def setup():
    global _initialized
    if _initialized:
        return
    _initialized = True

    os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)

    file_handler = logging.handlers.RotatingFileHandler(
        LOG_PATH,
        maxBytes=5 * 1024 * 1024,
        backupCount=3,
        encoding="utf-8",
    )
    file_handler.setFormatter(
        logging.Formatter(
            "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
    )

    queue_handler = logging.handlers.QueueHandler(_log_queue)
    listener = logging.handlers.QueueListener(_log_queue, file_handler, respect_handler_level=True)
    listener.start()

    root = logging.getLogger(config.SLUG)
    root.setLevel(logging.INFO)
    root.addHandler(queue_handler)


def get(name: str) -> logging.Logger:
    setup()
    return logging.getLogger(f"{config.SLUG}.{name}")
