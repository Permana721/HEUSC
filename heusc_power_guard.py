#!/usr/bin/env python3
import glob
import json
import logging
import os
import socket
import subprocess
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from config import settings  # noqa: E402

STATE_FILE = BASE_DIR / "power_outage_state.json"
LOG_FILE = Path("/home/permana/services/logs/power_guard.log")
CHECK_INTERVAL = 3

LOG_FILE.parent.mkdir(parents=True, exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] %(levelname)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[
        logging.FileHandler(LOG_FILE, encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ],
)


def is_ac_disconnected() -> bool:
    """Check whether the AC adapter is offline or the battery is discharging."""
    for ac_path in sorted(glob.glob("/sys/class/power_supply/A*/online")):
        try:
            with open(ac_path, "r", encoding="utf-8") as f:
                if f.read().strip() == "0":
                    return True
        except OSError:
            pass

    for bat_path in sorted(glob.glob("/sys/class/power_supply/BAT*/status")):
        try:
            with open(bat_path, "r", encoding="utf-8") as f:
                if f.read().strip() == "Discharging":
                    return True
        except OSError:
            pass

    return False


def has_internet(timeout: float = 3.0) -> bool:
    """Verify external network reachability via TCP handshake."""
    targets = [("1.1.1.1", 53), ("8.8.8.8", 53), ("discord.com", 443)]
    for host, port in targets:
        try:
            with socket.create_connection((host, port), timeout=timeout):
                return True
        except OSError:
            continue
    return False


def send_discord_alert(message: str) -> bool:
    """Open a DM channel with the owner and deliver the alert message."""
    headers = {
        "Authorization": f"Bot {settings.DISCORD_TOKEN}",
        "Content-Type": "application/json",
        "User-Agent": "HEUSC-PowerGuard/2.1",
    }

    try:
        # 1. Create or retrieve the Owner's DM channel ID
        dm_req = urllib.request.Request(
            "[https://discord.com/api/v10/users/@me/channels](https://discord.com/api/v10/users/@me/channels)",
            data=json.dumps({"recipient_id": str(settings.OWNER_DISCORD_ID)}).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(dm_req, timeout=8) as dm_resp:
            dm_data = json.loads(dm_resp.read().decode("utf-8"))
            dm_channel_id = dm_data["id"]

        # 2. Send the alert message directly into the DM channel
        msg_req = urllib.request.Request(
            f"[https://discord.com/api/v10/channels/](https://discord.com/api/v10/channels/){dm_channel_id}/messages",
            data=json.dumps({"content": message}).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(msg_req, timeout=8) as msg_resp:
            return 200 <= msg_resp.status < 300
    except Exception as exc:
        logging.error("Failed to deliver Discord DM notification: %s", exc)
        return False


def save_outage_state(start_dt: datetime) -> None:
    """Persist the power outage start timestamp atomically to disk."""
    data = {
        "outage_start_iso": start_dt.isoformat(),
        "outage_start_str": start_dt.strftime("%Y-%m-%d %H:%M:%S WIB"),
    }
    tmp_file = STATE_FILE.with_suffix(".json.tmp")
    with open(tmp_file, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp_file, STATE_FILE)


def format_duration(seconds: float) -> str:
    """Format elapsed seconds into a human-readable English duration string."""
    total_sec = max(0, int(seconds))
    hours, rem = divmod(total_sec, 3600)
    minutes, secs = divmod(rem, 60)
    parts = []
    if hours:
        parts.append(f"{hours} hour{'s' if hours != 1 else ''}")
    if minutes:
        parts.append(f"{minutes} minute{'s' if minutes != 1 else ''}")
    if secs or not parts:
        parts.append(f"{secs} second{'s' if secs != 1 else ''}")
    return " ".join(parts)


def trigger_immediate_shutdown() -> None:
    """Flush filesystem buffers and execute an immediate system halt."""
    logging.critical("Flushing disks and initiating immediate safe shutdown.")
    os.sync()
    subprocess.run(["/sbin/shutdown", "-h", "now"], check=False)
    sys.exit(0)


def process_pending_outage_report() -> None:
    """Check for an unreported outage from the previous session and notify Discord once online."""
    if not STATE_FILE.exists():
        return

    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            state = json.load(f)
    except Exception as exc:
        logging.error("Corrupted outage state file detected; removing: %s", exc)
        STATE_FILE.unlink(missing_ok=True)
        return

    start_iso = state.get("outage_start_iso")
    start_str = state.get("outage_start_str", "Unknown")
    logging.info("Pending power outage record found (started at %s). Waiting for network connectivity.", start_str)

    while not has_internet():
        if is_ac_disconnected():
            logging.warning("AC power disconnected again before recovery report could be sent. Shutting down.")
            trigger_immediate_shutdown()
        time.sleep(5)

    end_dt = settings.now_wib()
    end_str = end_dt.strftime("%Y-%m-%d %H:%M:%S WIB")

    duration_str = "Unknown"
    if start_iso:
        try:
            start_dt = datetime.fromisoformat(start_iso)
            duration_str = format_duration((end_dt - start_dt).total_seconds())
        except ValueError:
            pass

    report_msg = (
        "**[POWER OUTAGE RECOVERY REPORT]**\n"
        "The HEUSC server has resumed operation following a simultaneous power and network outage.\n"
        f"• **Outage Started:** `{start_str}`\n"
        f"• **System Restored:** `{end_str}`\n"
        f"• **Total Duration:** `{duration_str}`"
    )

    if send_discord_alert(report_msg):
        logging.info("Power outage recovery report successfully delivered via DM.")
        STATE_FILE.unlink(missing_ok=True)


def monitor_loop() -> None:
    """Continuously poll AC power status and handle outage scenarios."""
    logging.info("HEUSC Power Guard active. Monitoring AC power status.")
    while True:
        if is_ac_disconnected():
            now_dt = settings.now_wib()
            now_str = now_dt.strftime("%Y-%m-%d %H:%M:%S WIB")
            logging.critical("AC power disconnected at %s. Verifying network connectivity.", now_str)

            if has_internet():
                msg = (
                    "**[CRITICAL POWER ALERT]**\n"
                    f"AC power supply to the HEUSC server was disconnected at `{now_str}` "
                    "(network connectivity remains active). Initiating immediate safe shutdown "
                    "to prevent data corruption."
                )
                send_discord_alert(msg)
                trigger_immediate_shutdown()
            else:
                logging.critical("Network connectivity is also unavailable. Recording outage timestamp for post-boot reporting.")
                save_outage_state(now_dt)
                trigger_immediate_shutdown()

        time.sleep(CHECK_INTERVAL)


if __name__ == "__main__":
    process_pending_outage_report()
    monitor_loop()