"""Heusc Automated Server Assistant - Thin application bootstrap entry point."""

import fcntl
import os
import socket
import sys

# Prefer IPv4 DNS resolution for reliable Discord / API connections
_orig_getaddrinfo = socket.getaddrinfo


def _ipv4_first_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
    if family == 0:
        try:
            ipv4_res = _orig_getaddrinfo(host, port, socket.AF_INET, type, proto, flags)
            if ipv4_res:
                return ipv4_res
        except OSError:
            pass
    return _orig_getaddrinfo(host, port, family, type, proto, flags)


socket.getaddrinfo = _ipv4_first_getaddrinfo

from config.settings import BOT_LOG_FILE, DISCORD_TOKEN, LOCK_FILE_PATH
from infrastructure.unibi_scraper import UnibiScraper
from presentation.discord_bot import create_discord_bot
from services.elearning_service import ElearningService


def _acquire_single_instance_lock():
    handle = open(LOCK_FILE_PATH, "w", encoding="utf-8")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        handle.write(str(os.getpid()))
        handle.flush()
        return handle
    except BlockingIOError:
        print("[WARN] Another instance of HEUSC bot is already running. Exiting duplicate process.", flush=True)
        sys.exit(0)


def _configure_logging():
    log_dir = os.path.dirname(BOT_LOG_FILE)
    if log_dir:
        os.makedirs(log_dir, exist_ok=True)
    log_stream = open(BOT_LOG_FILE, "a", buffering=1, encoding="utf-8")
    sys.stdout = log_stream
    sys.stderr = log_stream


def main():
    _lock_handle = _acquire_single_instance_lock()
    _configure_logging()

    scraper = UnibiScraper()
    elearning_service = ElearningService(scraper)
    bot = create_discord_bot(elearning_service)
    bot.run(DISCORD_TOKEN)


if __name__ == "__main__":
    main()
