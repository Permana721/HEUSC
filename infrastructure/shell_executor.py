"""Safe Linux shell execution (passwordless sudoers-based, no SUDO_PASSWORD stored)."""

import os
import re
import subprocess
import time


class HeavyCommandIntercept(BaseException):
    """Raised when a long-running system command should be handed off to two-step execution."""

    def __init__(self, command: str):
        super().__init__(command)
        self.command = command


HEAVY_COMMAND_PATTERN = re.compile(
    r"\b("
    r"apt|apt-get|aptitude|dpkg|"
    r"pip\s+install|pip3\s+install|"
    r"npm\s+(?:install|i|update|upgrade|run\s+build)|"
    r"pnpm\s+(?:install|i|update|build)|"
    r"yarn\s+(?:install|upgrade|build)|"
    r"cargo\s+(?:build|install|update)|"
    r"go\s+(?:build|install|get|test)|"
    r"git\s+(?:clone|pull|fetch)|"
    r"wget|aria2c|rsync|"
    r"tar|unzip|7z|7za|"
    r"make|cmake|gcc|g\+\+|"
    r"speedtest|speedtest-cli|nmap"
    r")\b",
    re.IGNORECASE,
)

BLOCKED_COMMAND_PATTERN = re.compile(
    r"(rm\s+-[^\n]*r[^\n]*f\s+/(\s|$)|mkfs\.|dd\s+if=[^\n]*of=/dev/|:\(\)\s*\{|\b(shutdown|reboot|poweroff|halt)\b)",
    re.IGNORECASE,
)

PROTECTED_PATHS = [
    "/bin", "/boot", "/dev", "/etc", "/lib", "/lib64",
    "/opt", "/proc", "/root", "/run", "/sbin", "/srv",
    "/sys", "/usr", "/var",
]

RESTRICTED_COMMANDS = [
    "rm", "rmdir", "mv", "chmod", "chown", "dd", "mkfs", "shred", "wipefs",
]


def _normalize_noninteractive_sudo(command: str) -> str:
    """Replace bare 'sudo ' with 'sudo -n ' so commands never hang waiting for a password prompt."""
    return re.sub(r"\bsudo\s+(?!-n\b)", "sudo -n ", command)


class ShellExecutor:
    @staticmethod
    def is_heavy_command(command: str) -> bool:
        return bool(command and HEAVY_COMMAND_PATTERN.search(command))

    @classmethod
    def validate_command_safety(cls, command: str) -> tuple[bool, str]:
        normalized_cmd = command.strip()

        if BLOCKED_COMMAND_PATTERN.search(normalized_cmd):
            return False, "Security violation: Destructive or power-state system commands are prohibited."

        if re.search(r"\brm\s+(-[a-zA-Z]*r[a-zA-Z]*\s+|-[a-zA-Z]*f[a-zA-Z]*\s+)*(/|\*)\b", normalized_cmd):
            return False, "Security violation: Root or wildcard deletion is strictly prohibited."

        tokens = re.split(r"[;&|]+", normalized_cmd)
        for token in tokens:
            words = token.strip().split()
            if not words:
                continue

            idx = 0
            if words[0] == "sudo":
                idx = 1
                while idx < len(words) and words[idx].startswith("-"):
                    idx += 1
            if idx >= len(words):
                continue

            cmd_verb = words[idx]
            if cmd_verb in RESTRICTED_COMMANDS:
                for path in PROTECTED_PATHS:
                    if re.search(rf"(^|\s){re.escape(path)}(/|\s|$)", token):
                        return False, f"Security violation: Modifying or deleting system directory '{path}' is prohibited."
                if re.search(r"(^|\s)/(\s|$)", token):
                    return False, "Security violation: Operation on root directory '/' is prohibited."

        return True, "Command validated."

    @classmethod
    def execute_light_command(cls, command: str) -> str:
        is_safe, message = cls.validate_command_safety(command)
        if not is_safe:
            return f"[SECURITY BLOCK] {message}"

        env = os.environ.copy()
        env["DEBIAN_FRONTEND"] = "noninteractive"
        env["NEEDRESTART_MODE"] = "a"
        env["APT_LISTCHANGES_FRONTEND"] = "none"
        env["TZ"] = "Asia/Jakarta"

        cmd_to_run = _normalize_noninteractive_sudo(command.strip())

        try:
            process = subprocess.run(
                ["bash", "-lc", cmd_to_run],
                stdin=subprocess.DEVNULL,
                text=True,
                capture_output=True,
                timeout=180,
                env=env,
            )
            output = (process.stdout or "") + "\n" + (process.stderr or "")
            clean_output = re.sub(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])", "", output).strip()

            if not clean_output:
                return f"Command executed successfully with return code {process.returncode} (no output)."
            return clean_output[:3500]
        except subprocess.TimeoutExpired:
            return "[ERROR] Command execution timed out after 180 seconds."
        except Exception as e:
            return f"[ERROR] Command execution failed: {e}"

    @classmethod
    def execute_heavy_command(cls, command: str) -> tuple[int, float, str]:
        is_safe, message = cls.validate_command_safety(command)
        if not is_safe:
            return 1, 0.0, f"[SECURITY BLOCK] {message}"

        env = os.environ.copy()
        env["DEBIAN_FRONTEND"] = "noninteractive"
        env["NEEDRESTART_MODE"] = "a"
        env["APT_LISTCHANGES_FRONTEND"] = "none"
        env["TERM"] = "dumb"

        cmd_to_run = _normalize_noninteractive_sudo(command.strip())

        start_ts = time.monotonic()
        try:
            proc = subprocess.run(
                ["bash", "-lc", cmd_to_run],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                env=env,
                timeout=900,
            )
            elapsed = time.monotonic() - start_ts
            stdout_clean = (proc.stdout or "").strip()
            stderr_clean = (proc.stderr or "").strip()

            if proc.returncode == 0:
                output = stdout_clean or stderr_clean or "(Command completed with no terminal output.)"
            else:
                output = f"{stdout_clean}\n{stderr_clean}".strip() or "(Command failed with no terminal output.)"

            return proc.returncode, elapsed, output
        except subprocess.TimeoutExpired as e:
            elapsed = time.monotonic() - start_ts
            partial = ((e.stdout or "") + "\n" + (e.stderr or "")).strip()
            msg = f"[TIMEOUT] Command exceeded maximum execution limit of 900 seconds.\n{partial}".strip()
            return 124, elapsed, msg
        except Exception as e:
            elapsed = time.monotonic() - start_ts
            return 1, elapsed, f"[ERROR] Failed to execute command: {e}"

    @staticmethod
    def get_device_temperature() -> str:
        try:
            thermal_output = subprocess.check_output(
                ["cat", "/sys/class/thermal/thermal_zone0/temp"],
                universal_newlines=True,
            )
            temp_celsius = float(thermal_output.strip()) / 1000.0
            return f"{temp_celsius:.1f} C"
        except Exception:
            return "Temperature sensor data unavailable."

    @staticmethod
    def run_fastfetch() -> str:
        try:
            raw_output = subprocess.check_output(
                ["fastfetch", "--pipe"],
                universal_newlines=True,
                stderr=subprocess.STDOUT,
            )
            clean_output = re.sub(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])", "", raw_output)
            return clean_output.strip()
        except Exception as e:
            return f"Execution failure for fastfetch utility: {e}"
