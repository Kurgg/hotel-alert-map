import os

os.environ.setdefault("RUN_WATCHER", "0")

from app import init_db, watcher_loop


if __name__ == "__main__":
    init_db()
    watcher_loop()
