"""Deterministic parser for routine Debian server administration commands."""

import re
import shlex
from dataclasses import dataclass
from typing import Optional
from infrastructure.script_runner import SUPPORTED_EXTENSIONS


@dataclass
class BasicCommandAction:
    kind: str  # "heavy", "fastfetch", "light"
    command: str
    description: str


UPDATE_SYSTEM_PATTERN = re.compile(
    r"^(?:please\s+)?(?:update\s+(?:the\s+)?(?:system|server|packages?|os)|upgrade\s+(?:the\s+)?system|apt\s+update\s*(?:&|&&|and)\s*(?:apt\s+)?upgrade)(?:\s+now)?[.!?]*$",
    re.IGNORECASE,
)

INSTALL_APP_PATTERN = re.compile(
    r"^(?:please\s+)?(?:sudo\s+)?(?:apt(?:-get)?\s+)?install\s+([a-zA-Z0-9.+_-]+(?:\s+[a-zA-Z0-9.+_-]+)*)(?:\s+-y)?[.!?]*$",
    re.IGNORECASE,
)

REMOVE_APP_PATTERN = re.compile(
    r"^(?:please\s+)?(?:sudo\s+)?(?:apt(?:-get)?\s+)?(?:remove|uninstall|purge)\s+([a-zA-Z0-9.+_-]+(?:\s+[a-zA-Z0-9.+_-]+)*)(?:\s+-y)?[.!?]*$",
    re.IGNORECASE,
)

SERVICE_CONTROL_PATTERN = re.compile(
    r"^(?:please\s+)?(?:sudo\s+)?(?:systemctl\s+)?(start|stop|restart|reload|status)\s+(?:service\s+)?([a-zA-Z0-9@._-]+)(?:\s+service)?[.!?]*$",
    re.IGNORECASE,
)

FASTFETCH_PATTERN = re.compile(
    r"^(?:please\s+)?(?:run\s+|show\s+|display\s+)?(?:fastfetch|neofetch|system\s+info|server\s+specs?)[.!?]*$",
    re.IGNORECASE,
)

SYSTEM_STATUS_PATTERN = re.compile(
    r"^(?:please\s+)?(?:check\s+)?(?:system\s+status|server\s+status|uptime|disk\s+usage|ram\s+usage|memory\s+usage)[.!?]*$",
    re.IGNORECASE,
)

RUNNING_SERVICES_PATTERN = re.compile(
    r"^(?:how\s+many\s+services\s+(?:are\s+)?running(?:\s+in\s+(?:the\s+)?background)?|list\s+running\s+services|check\s+(?:running\s+)?services)[?!.]*$",
    re.IGNORECASE,
)


def _sanitize_package_names(raw_packages: str) -> Optional[str]:
    tokens = [t.strip() for t in raw_packages.split() if t.strip() and t.strip() != "-y"]
    if not tokens:
        return None
    safe_tokens = []
    for tok in tokens:
        if not re.match(r"^[a-zA-Z0-9][a-zA-Z0-9.+_-]*$", tok):
            return None
        safe_tokens.append(shlex.quote(tok))
    return " ".join(safe_tokens)


def parse_basic_command(user_prompt: str) -> Optional[BasicCommandAction]:
    """Map standard administrative instructions to deterministic Debian commands."""
    text = (user_prompt or "").strip()
    if not text:
        return None

    # Bypass deterministic apt/systemctl routing when the prompt targets custom script files
    lower = text.lower()
    if re.search(r"\bscripts?\b", lower) or any(lower.endswith(ext) or f"{ext} " in lower for ext in SUPPORTED_EXTENSIONS):
        return None

    if UPDATE_SYSTEM_PATTERN.match(text):
        return BasicCommandAction(
            kind="heavy",
            command="sudo apt update && sudo apt upgrade -y",
            description="Update package lists and upgrade installed system packages",
        )

    m_install = INSTALL_APP_PATTERN.match(text)
    if m_install:
        pkgs = _sanitize_package_names(m_install.group(1))
        if pkgs:
            return BasicCommandAction(
                kind="heavy",
                command=f"sudo apt update && sudo apt install -y {pkgs}",
                description=f"Install package(s): {pkgs}",
            )

    m_remove = REMOVE_APP_PATTERN.match(text)
    if m_remove:
        pkgs = _sanitize_package_names(m_remove.group(1))
        if pkgs:
            return BasicCommandAction(
                kind="heavy",
                command=f"sudo apt remove -y {pkgs}",
                description=f"Remove package(s): {pkgs}",
            )

    m_service = SERVICE_CONTROL_PATTERN.match(text)
    if m_service:
        action = m_service.group(1).lower()
        svc_name = m_service.group(2).strip()
        if re.match(r"^[a-zA-Z0-9@._-]+$", svc_name):
            quoted_svc = shlex.quote(svc_name)
            if action == "status":
                cmd = f"systemctl status {quoted_svc} --no-pager"
            else:
                cmd = f"sudo systemctl {action} {quoted_svc} && systemctl is-active {quoted_svc}"
            return BasicCommandAction(
                kind="light",
                command=cmd,
                description=f"Systemd service {action}: {svc_name}",
            )

    if FASTFETCH_PATTERN.match(text):
        return BasicCommandAction(
            kind="fastfetch",
            command="fastfetch",
            description="Display server hardware and operating system summary via fastfetch",
        )

    if SYSTEM_STATUS_PATTERN.match(text):
        return BasicCommandAction(
            kind="light",
            command="uptime && echo '--- MEMORY ---' && free -h && echo '--- DISK ---' && df -h /",
            description="Check server uptime, memory utilization, and root storage usage",
        )

    if RUNNING_SERVICES_PATTERN.match(text):
        return BasicCommandAction(
            kind="light",
            command="systemctl list-units --type=service --state=running --no-pager",
            description="List all active background systemd services",
        )

    return None