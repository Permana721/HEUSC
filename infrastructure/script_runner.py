"""Background custom script runner organized by language subfolders inside SCRIPT_DIR."""

import os
import signal
import subprocess
import time
from config.settings import SCRIPT_DIR, SCRIPT_LOG_DIR

os.makedirs(SCRIPT_DIR, exist_ok=True)
os.makedirs(SCRIPT_LOG_DIR, exist_ok=True)

# Mapping extension -> (language_subfolder, runtime_command)
LANGUAGE_MAP: dict[str, tuple[str, list[str]]] = {
    ".py": ("python", ["python3", "-u"]),
    ".js": ("javascript", ["node"]),
    ".mjs": ("javascript", ["node"]),
    ".cjs": ("javascript", ["node"]),
    ".sh": ("bash", ["bash"]),
}

SUPPORTED_EXTENSIONS = tuple(LANGUAGE_MAP.keys())


class ScriptRunner:
    @staticmethod
    def get_language_folder(script_name: str) -> str:
        ext = os.path.splitext(script_name.strip().lower())[1]
        if ext in LANGUAGE_MAP:
            return LANGUAGE_MAP[ext][0]
        return "other"

    @classmethod
    def get_save_path(cls, filename: str) -> tuple[str, str]:
        """Return (relative_label, full_path) inside the matching language subfolder."""
        safe_name = os.path.basename(filename.strip())
        lang_folder = cls.get_language_folder(safe_name)
        target_dir = os.path.join(SCRIPT_DIR, lang_folder)
        os.makedirs(target_dir, exist_ok=True)
        return f"{lang_folder}/{safe_name}", os.path.join(target_dir, safe_name)

    @classmethod
    def resolve_script_path(cls, script_name: str) -> tuple[str, str | None, str]:
        """Locate a script inside language subfolders (or SCRIPT_DIR root as fallback).
        Returns (safe_name, full_path_or_None, display_rel_path).
        """
        raw = script_name.strip().lstrip("/")
        safe_name = os.path.basename(raw)

        # 1. Check relative path such as 'python/github_waka.py'
        direct_rel = os.path.normpath(os.path.join(SCRIPT_DIR, raw))
        if direct_rel.startswith(os.path.abspath(SCRIPT_DIR)) and os.path.isfile(direct_rel):
            rel = os.path.relpath(direct_rel, SCRIPT_DIR)
            return safe_name, direct_rel, rel

        # 2. Check matching language subfolder by extension
        lang_folder = cls.get_language_folder(safe_name)
        candidate = os.path.join(SCRIPT_DIR, lang_folder, safe_name)
        if os.path.isfile(candidate):
            return safe_name, candidate, f"{lang_folder}/{safe_name}"

        # 3. Scan all subfolders inside SCRIPT_DIR
        for entry in sorted(os.listdir(SCRIPT_DIR)):
            if entry.startswith("."):
                continue
            sub_dir = os.path.join(SCRIPT_DIR, entry)
            if os.path.isdir(sub_dir):
                sub_candidate = os.path.join(sub_dir, safe_name)
                if os.path.isfile(sub_candidate):
                    return safe_name, sub_candidate, f"{entry}/{safe_name}"

        # 4. Fallback to SCRIPT_DIR root
        root_candidate = os.path.join(SCRIPT_DIR, safe_name)
        if os.path.isfile(root_candidate):
            return safe_name, root_candidate, safe_name

        return safe_name, None, safe_name

    @classmethod
    def _get_log_and_pid_paths(cls, safe_name: str) -> tuple[str, str]:
        log_path = os.path.join(SCRIPT_LOG_DIR, f"{safe_name}.log")
        pid_path = os.path.join(SCRIPT_LOG_DIR, f"{safe_name}.pid")
        return log_path, pid_path

    @staticmethod
    def _is_pid_running(pid_path: str) -> int:
        if not os.path.exists(pid_path):
            return 0
        try:
            with open(pid_path, "r", encoding="utf-8") as f:
                pid = int(f.read().strip())
            os.kill(pid, 0)
            return pid
        except (ValueError, ProcessLookupError, PermissionError, OSError):
            return 0

    @staticmethod
    def _tail_log_safe(log_path: str, lines: int = 35, max_bytes: int = 16384) -> str:
        """Read trailing log lines while preserving indentation and intentional blank lines."""
        if not os.path.exists(log_path):
            return "(Log file not found)"
        try:
            file_size = os.path.getsize(log_path)
            if file_size == 0:
                return "(Log is currently empty)"

            with open(log_path, "rb") as f:
                if file_size > max_bytes:
                    f.seek(file_size - max_bytes)
                raw_data = f.read()

            text = raw_data.decode("utf-8", errors="replace")
            text = text.replace("\r\n", "\n").replace("\r", "\n")

            all_lines = []
            prev_blank = False
            for raw_line in text.split("\n"):
                stripped_right = raw_line.rstrip()
                if not stripped_right:
                    if all_lines and not prev_blank:
                        all_lines.append("")
                        prev_blank = True
                else:
                    all_lines.append(stripped_right)
                    prev_blank = False

            while all_lines and not all_lines[-1]:
                all_lines.pop()

            if not all_lines:
                return "(No readable output yet)"

            selected = all_lines[-lines:]
            cleaned = [line[:300] + "..." if len(line) > 300 else line for line in selected]
            return "\n".join(cleaned)
        except Exception as e:
            return f"(Error reading log tail: {e})"

    @classmethod
    def run_script(cls, script_name: str, wait_timeout: float = 6.0) -> str:
        safe_name, script_path, rel_path = cls.resolve_script_path(script_name)
        log_path, pid_path = cls._get_log_and_pid_paths(safe_name)

        if not script_path:
            return f"Execution Failed: Script '{safe_name}' not found in {SCRIPT_DIR} (or its language subfolders)."

        running_pid = cls._is_pid_running(pid_path)
        if running_pid:
            return f"Script '{rel_path}' is already running (PID: {running_pid})."

        ext = os.path.splitext(safe_name.lower())[1]
        runtime = LANGUAGE_MAP[ext][1] if ext in LANGUAGE_MAP else ["bash"]
        cmd = [*runtime, script_path]

        try:
            with open(log_path, "wb") as log_file:
                proc = subprocess.Popen(
                    cmd,
                    cwd=os.path.dirname(script_path),
                    stdin=subprocess.DEVNULL,
                    stdout=log_file,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )

            with open(pid_path, "w", encoding="utf-8") as pf:
                pf.write(str(proc.pid))

            deadline = time.monotonic() + wait_timeout
            exit_code = proc.poll()
            while exit_code is None and time.monotonic() < deadline:
                time.sleep(0.25)
                exit_code = proc.poll()

            output = cls._tail_log_safe(log_path, lines=35)

            if exit_code is None:
                status = f"SUCCESS - Running in background (PID: {proc.pid})"
            elif exit_code == 0:
                status = "SUCCESS - Completed (Exit Code: 0)"
            else:
                status = f"FAILED - Terminated with error (Exit Code: {exit_code})"

            return f"Script: {rel_path}\nStatus: {status}\n\n{output}"
        except Exception as e:
            return f"Execution Error while starting '{rel_path}': {e}"

    @classmethod
    def check_progress(cls, script_name: str, lines: int = 15) -> str:
        safe_name, _, rel_path = cls.resolve_script_path(script_name)
        log_path, pid_path = cls._get_log_and_pid_paths(safe_name)

        if not os.path.exists(log_path):
            return f"No execution log found for '{safe_name}'."

        running_pid = cls._is_pid_running(pid_path)
        state = f"RUNNING (PID: {running_pid})" if running_pid else "STOPPED / FINISHED"
        formatted_output = cls._tail_log_safe(log_path, lines=lines)

        return (
            f"Script: {rel_path}\n"
            f"Current State: {state}\n\n"
            f"{formatted_output}"
        )

    @classmethod
    def stop_script(cls, script_name: str) -> str:
        safe_name, _, rel_path = cls.resolve_script_path(script_name)
        _, pid_path = cls._get_log_and_pid_paths(safe_name)
        running_pid = cls._is_pid_running(pid_path)

        if not running_pid:
            return f"Script '{rel_path}' is not currently running."

        try:
            os.killpg(os.getpgid(running_pid), signal.SIGTERM)
        except Exception:
            try:
                os.kill(running_pid, signal.SIGKILL)
            except Exception as e:
                return f"Failed to stop '{rel_path}': {e}"

        if os.path.exists(pid_path):
            os.remove(pid_path)
        return f"Script '{rel_path}' (PID: {running_pid}) has been terminated successfully."

    @classmethod
    def delete_script(cls, script_name: str) -> str:
        safe_name, script_path, rel_path = cls.resolve_script_path(script_name)
        log_path, pid_path = cls._get_log_and_pid_paths(safe_name)

        if not script_path:
            return f"Deletion Failed: Script '{safe_name}' not found in {SCRIPT_DIR} (or its language subfolders)."

        running_pid = cls._is_pid_running(pid_path)
        if running_pid:
            cls.stop_script(safe_name)

        try:
            os.remove(script_path)
            if os.path.exists(log_path):
                os.remove(log_path)
            if os.path.exists(pid_path):
                os.remove(pid_path)
            return f"Script '{rel_path}' has been permanently deleted."
        except Exception as e:
            return f"Failed to delete '{rel_path}': {e}"

    @classmethod
    def list_scripts(cls) -> str:
        found: list[tuple[str, str]] = []

        for entry in sorted(os.listdir(SCRIPT_DIR)):
            if entry.startswith("."):
                continue
            full = os.path.join(SCRIPT_DIR, entry)
            if os.path.isdir(full):
                for fname in sorted(os.listdir(full)):
                    if not fname.startswith(".") and os.path.isfile(os.path.join(full, fname)):
                        found.append((f"{entry}/{fname}", fname))
            elif os.path.isfile(full):
                found.append((entry, entry))

        if not found:
            return f"No scripts found in {SCRIPT_DIR}."

        report = []
        for rel_path, fname in found:
            _, pid_path = cls._get_log_and_pid_paths(fname)
            pid = cls._is_pid_running(pid_path)
            status = f"RUNNING (PID: {pid})" if pid else "IDLE"
            report.append(f"- {rel_path} [{status}]")
        return f"Available Scripts in {SCRIPT_DIR}:\n" + "\n".join(report)