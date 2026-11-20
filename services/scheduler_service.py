"""Scheduled routines: 3x daily UNIBI sync/reminders, custom cron jobs, and deadline countdown alarms."""

import asyncio
import os
from datetime import datetime
from config.settings import OWNER_DISCORD_ID, SCRIPT_DIR, now_wib
from infrastructure.script_runner import ScriptRunner
from infrastructure.shell_executor import ShellExecutor
from infrastructure.storage import (
    AlarmRepository,
    BotSettingsRepository,
    CronJobRepository,
    TaskRepository,
)
from services.elearning_service import ElearningService


def is_day_matched(days_rule: str, now: datetime) -> bool:
    rule = days_rule.strip().lower()
    weekday_idx = now.weekday()
    day_names = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
    current_day_str = day_names[weekday_idx]

    if rule in ("daily", "everyday", "all", "*"):
        return True
    if rule in ("mon-sat", "senin-sabtu"):
        return weekday_idx <= 5
    if rule in ("mon-fri", "weekdays"):
        return weekday_idx <= 4
    tokens = [d.strip()[:3] for d in rule.split(",")]
    return current_day_str in tokens


def get_script_code_snippet(target_script: str, max_lines: int = 12, max_chars: int = 650) -> str:
    _, script_path, _ = ScriptRunner.resolve_script_path(target_script)
    if not script_path:
        expanded = os.path.expanduser(target_script)
        script_path = expanded if os.path.isfile(expanded) else ""

    if not script_path:
        return ""

    try:
        with open(script_path, "r", encoding="utf-8", errors="replace") as f:
            lines = [line.rstrip() for line in f.readlines() if line.strip()]
        snippet = "\n".join(lines[:max_lines]).replace("```", "'''")
        if len(snippet) > max_chars:
            snippet = snippet[:max_chars] + "\n... (truncated)"
        elif len(lines) > max_lines:
            snippet += "\n... (truncated)"
        return snippet
    except Exception:
        return ""


def format_cron_terminal_output(raw_output: str, success: bool, max_lines: int = 35, max_chars: int = 1500) -> str:
    """Extract trailing terminal output while preserving indentation and blank lines."""
    clean = raw_output.replace("```text", "").replace("```", "").strip()
    lines = []
    prev_blank = False
    for raw_line in clean.splitlines():
        stripped_right = raw_line.rstrip()
        if not stripped_right:
            if lines and not prev_blank:
                lines.append("")
                prev_blank = True
        else:
            lines.append(stripped_right)
            prev_blank = False

    while lines and not lines[-1]:
        lines.pop()

    if not lines:
        if success:
            return "[Process completed successfully (Exit Code: 0) — no stdout output produced.]"
        return "[Process terminated with errors (Non-zero Exit Code) — no stdout output produced.]"

    tail_lines = lines[-max_lines:] if len(lines) > max_lines else lines
    formatted = "\n".join(tail_lines)
    if len(formatted) > max_chars:
        formatted = "...\n" + formatted[-max_chars:]

    return formatted


async def execute_cron_target(target_script: str) -> tuple[bool, str]:
    _, script_path, _ = ScriptRunner.resolve_script_path(target_script)
    if script_path:
        res = await asyncio.to_thread(ScriptRunner.run_script, target_script)
        success = "FAILED" not in res and "Execution Failed" not in res and "Execution Error" not in res
        return success, res

    expanded_path = os.path.expanduser(target_script)
    if os.path.isfile(expanded_path):
        cmd = f"python3 {expanded_path}" if expanded_path.endswith(".py") else f"bash {expanded_path}"
        out = await asyncio.to_thread(ShellExecutor.execute_light_command, cmd)
        return ("[ERROR]" not in out), out

    out = await asyncio.to_thread(ShellExecutor.execute_light_command, target_script)
    return ("[ERROR]" not in out and "[SECURITY BLOCK]" not in out), out


class SchedulerService:
    def __init__(self, elearning_service: ElearningService, send_chunked_cb):
        self.elearning = elearning_service
        self.send_chunked = send_chunked_cb
        self.last_routine_slot_executed: str | None = None

    async def tick(self, channel) -> None:
        now = now_wib()
        current_hhmm = now.strftime("%H:%M")
        today_str = now.strftime("%Y-%m-%d")

        settings = BotSettingsRepository.load()
        scraper_enabled = settings.get("unibi_scraper_enabled", True)
        reminders_enabled = settings.get("task_reminders_enabled", True)

        await self._run_daily_routine(channel, now, current_hhmm, today_str, scraper_enabled, reminders_enabled)
        await self._run_cron_jobs(channel, now, current_hhmm, today_str)
        if reminders_enabled:
            await self._run_deadline_alarms(channel, now)

    async def _run_daily_routine(self, channel, now, current_hhmm, today_str, scraper_enabled, reminders_enabled):
        if now.weekday() > 5 or current_hhmm not in ("08:00", "12:00", "16:00"):
            return

        slot_key = f"{today_str}_{current_hhmm}"
        if self.last_routine_slot_executed == slot_key:
            return
        self.last_routine_slot_executed = slot_key

        if not (scraper_enabled or reminders_enabled):
            return

        try:
            new_assignments = []
            new_materials = []

            if scraper_enabled:
                _, new_assignments, new_materials = await asyncio.to_thread(
                    self.elearning.sync_assignments_and_register_alarms
                )
                if self.elearning.scraper.last_error and channel:
                    log_snippet = "\n".join(self.elearning.scraper.session_logs[-10:])
                    err_alert = (
                        f"**[E-LEARNING SYNC FAILED - {current_hhmm} WIB]**\n"
                        f"**Reason:** {self.elearning.scraper.last_error}\n\n"
                        f"**Latest Diagnostic Logs:**\n```text\n{log_snippet[:1200]}\n```\n"
                        f"*Use `!scraperlog` to view full diagnostic logs.*"
                    )
                    await self.send_chunked(channel, err_alert)

            report_lines = []
            if scraper_enabled and (new_assignments or new_materials):
                report_lines.append(f"**[AUTOMATIC E-LEARNING SCAN - {current_hhmm} WIB]**")
                if new_assignments:
                    report_lines.append(f"\nDiscovered **{len(new_assignments)} New Assignment(s) / Quiz(zes)**:")
                    for idx, item in enumerate(new_assignments, 1):
                        dl = item.get("deadline") or "No Specific Deadline"
                        report_lines.append(f"{idx}. **{item['title']}** ({item['course']}) — Deadline: `{dl}`")
                if new_materials:
                    report_lines.append(f"\nDiscovered **{len(new_materials)} New Material(s)** (Saved to Materials List):")
                    for idx, item in enumerate(new_materials, 1):
                        report_lines.append(f"{idx}. **{item['title']}** ({item['course']})")

            if reminders_enabled:
                pending_assignments = TaskRepository.get_pending_tasks(category="assignment")
                if pending_assignments:
                    if not report_lines:
                        report_lines.append(f"**[TASK LIST REMINDER ({current_hhmm} WIB)]**")
                    else:
                        report_lines.append("\n---")
                        report_lines.append("**[ACTIVE ASSIGNMENTS & QUIZZES REMINDER]**")

                    report_lines.append(
                        f"You currently have **{len(pending_assignments)}** pending assignment(s) in your Task List:"
                    )
                    for idx, task in enumerate(pending_assignments, 1):
                        dl_display = task.get("deadline") or "No deadline specified"
                        report_lines.append(
                            f"{idx}. **{task['title']}**\n"
                            f"   - Course: {task['course']}\n"
                            f"   - Deadline: `{dl_display}`"
                        )
                    report_lines.append(
                        '\n*Reply with "I finished [task title]" or "Done [task title]" to mark it complete and disable further reminders.*'
                    )

            if channel and report_lines:
                await self.send_chunked(channel, "\n".join(report_lines))
        except Exception as e:
            print(f"[ERROR] 3x Daily routine check failed: {e}", flush=True)
            if channel:
                await channel.send(
                    f"**[SYSTEM SCHEDULER ERROR - {current_hhmm} WIB]**\n"
                    f"Failed to execute E-Learning sync: `{e}`"
                )

    async def _run_cron_jobs(self, channel, now, current_hhmm, today_str):
        try:
            jobs = CronJobRepository.load_jobs()
            jobs_modified = False
            for job in jobs:
                if not job.get("enabled", True):
                    continue
                if job.get("time_hhmm") == current_hhmm and job.get("last_run_date") != today_str:
                    if is_day_matched(job.get("days", "daily"), now):
                        job["last_run_date"] = today_str
                        jobs_modified = True
                        CronJobRepository.save_jobs(jobs)

                        print(f"[CRON] Executing scheduled job '{job['name']}' -> {job['target_script']}", flush=True)
                        success, output = await execute_cron_target(job["target_script"])
                        terminal_snippet = format_cron_terminal_output(output, success)

                        if channel:
                            status_label = "SUCCESS" if success else "FAILED"
                            ext = os.path.splitext(job["target_script"])[1].lstrip(".") or "text"
                            code_snippet = get_script_code_snippet(job["target_script"])

                            msg_parts = [
                                f"**[CRON JOB REPORT: {job['name']}]**",
                                f"- Target Script: `{job['target_script']}`",
                                f"- Scheduled Time: `{job['time_hhmm']} WIB`",
                                f"- Execution Status: **{status_label}**",
                                f"\n**Terminal Execution Output:**\n```text\n{terminal_snippet}\n```",
                            ]
                            if code_snippet:
                                msg_parts.append(f"\n**Executed Code Snippet:**\n```{ext}\n{code_snippet}\n```")

                            await self.send_chunked(channel, "\n".join(msg_parts))
            if jobs_modified:
                CronJobRepository.save_jobs(jobs)
        except Exception as e:
            print(f"[ERROR] Cron job evaluation failed: {e}", flush=True)

    async def _run_deadline_alarms(self, channel, now):
        try:
            alarms = AlarmRepository.load_alarms()
            if not alarms:
                return

            updated = False
            thresholds = [
                ("24h", 24 * 3600, "24 hours"),
                ("6h", 6 * 3600, "6 hours"),
                ("1h", 3600, "1 hour"),
            ]

            for alarm in alarms:
                try:
                    deadline_dt = datetime.strptime(alarm["deadline"], "%Y-%m-%d %H:%M")
                    seconds_left = (deadline_dt - now).total_seconds()
                    if seconds_left <= 0:
                        continue

                    for stage_key, stage_seconds, stage_label in thresholds:
                        if seconds_left <= stage_seconds and stage_key not in alarm["notified_stages"]:
                            alarm["notified_stages"].append(stage_key)
                            updated = True
                            if channel:
                                hours_rem = int(seconds_left // 3600)
                                mins_rem = int((seconds_left % 3600) // 60)
                                msg = (
                                    f"**[SYSTEM DEADLINE ALARM]**\n"
                                    f"Assignment deadline approaching (Threshold: **{stage_label}**)\n"
                                    f"- Title: **{alarm['title']}**\n"
                                    f"- Course: {alarm['course']}\n"
                                    f"- Deadline: `{alarm['deadline']} WIB`\n"
                                    f"- Remaining Time: **{hours_rem} hours, {mins_rem} minutes**."
                                )
                                await channel.send(msg)
                            break
                except Exception as eval_err:
                    print(f"[ERROR] Failed to evaluate alarm '{alarm.get('title')}': {eval_err}", flush=True)

            if updated:
                AlarmRepository.save_alarms(alarms)
        except Exception as e:
            print(f"[ERROR] Alarm check error: {e}", flush=True)