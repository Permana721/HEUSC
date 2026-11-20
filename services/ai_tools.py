"""AI tool registry, OpenAI schema builder, and system prompt definition."""

import inspect
import json
import os
from config.settings import OWNER_DISCORD_ID, SCRIPT_DIR
from infrastructure.script_runner import ScriptRunner
from infrastructure.shell_executor import HeavyCommandIntercept, ShellExecutor
from infrastructure.storage import (
    AlarmRepository,
    BotSettingsRepository,
    CronJobRepository,
    TaskRepository,
)
from infrastructure.web_client import scrape_webpage, search_web
from services.elearning_service import ElearningService


def _format_terminal_snippet(output: str, max_lines: int = 40, max_chars: int = 1850) -> str:
    """Sanitize and trim terminal output while preserving indentation and blank lines."""
    clean = output.replace("```", "'''").strip()
    if not clean:
        return "(No output returned)"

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

    snippet = "\n".join(lines[-max_lines:]) if len(lines) > max_lines else "\n".join(lines)
    if len(snippet) > max_chars:
        snippet = "...\n" + snippet[-max_chars:]
    return snippet


def build_system_instruction() -> str:
    return (
        f"You are Heusc, the personal assistant of <@{OWNER_DISCORD_ID}> operating on an automated "
        "Debian 13 (x86_64) home server configured to the Asia/Jakarta (WIB, UTC+7) timezone. "
        "1. Greetings & Identity Behavior: "
        "   - Do NOT introduce yourself automatically when greeted or when executing standard requests. "
        "   - If the user simply greets you (e.g., 'Hi', 'Hello', 'Hey'), respond concisely and formally with 'How can I help you, sir?' without introducing yourself. "
        f"   - ONLY introduce yourself when explicitly requested by the user (e.g., 'Heusc introduce yourself', 'introduce yourself', or 'who are you'). "
        f"     When explicitly asked to introduce yourself, formally state that you are Heusc, the personal assistant of <@{OWNER_DISCORD_ID}>, "
        f"     and that your duty is to assist <@{OWNER_DISCORD_ID}> in exploring, managing, and automating any requested tasks or system operations. "
        "2. Language & Tone: "
        "   - Always respond in clear, formal, polite, and professional English. Never use emojis or informal slang. "
        "   - Strictly avoid using Indonesian unless the user initiates the message in Indonesian from the very beginning (if the user writes in Indonesian, respond in formal, polite Indonesian). "
        "3. Assignment & Material Management (Task List): "
        "   - Whenever asked to check assignments from the portal manually right now, call scan_unibi_assignments(). "
        "   - Clearly separate the presentation into two distinct sections: "
        "     (A) 'Active Assignments & Quizzes (Task List - Reminded 3x Daily)' for items with category='assignment', and "
        "     (B) 'Reading Materials & Activities Without Deadlines' for items with category='material'. "
        "   - If the user says they have completed a task (e.g. 'I finished...', 'Done', 'Mark completed'), "
        "     ALWAYS call complete_task_item(title_query) to remove it from active reminders. "
        "   - If the user asks to reclassify a Material into an Assignment/Task or vice versa, "
        "     ALWAYS call update_task_item_category(title_query, new_category, deadline_iso). "
        "4. Toggle UNIBI Scraping & Task Reminders: "
        "   - Whenever the user asks to turn on/off, enable/disable, or pause/resume UNIBI web scraping and/or assignment/task reminders, "
        "     ALWAYS call update_elearning_settings(unibi_scraper, task_reminders) using 'enable', 'disable', or 'keep'. "
        "   - When asked whether UNIBI scraping or task reminders are currently active, call get_elearning_settings(). "
        "5. Cron Job Management (Scheduled Script Execution): "
        "   - Whenever the user asks to schedule a script at a specific time (including a newly uploaded script attachment), "
        "     IMMEDIATELY call add_or_update_cron_job(name, target_script, time_hhmm, days) using 24-hour 'HH:MM' format "
        "     (e.g. '9 PM' or '21:00' -> '21:00', '8 PM' -> '20:00') and the script relative path/filename as target_script. "
        "   - When asked what scripts are scheduled, call list_cron_jobs(). "
        "   - When asked to delete a cron job, call remove_cron_job(). "
        "6. Custom Script Management (Language-Organized): "
        "   - All user scripts are stored inside ~/services/heusc/script/<language>/ (e.g., python/, javascript/, bash/). "
        "   - Whenever asked to run a script (including WakaTime scripts or any other script), if you are not 100% certain of the exact filename, "
        "     call list_custom_scripts() FIRST to verify the exact filename, then call run_custom_script(script_name) ONCE. "
        "   - Whenever asked to delete or remove a custom script file (e.g., 'remove script jo.py', 'delete github_waka.py'), "
        "     ALWAYS call delete_custom_script(script_name) — NEVER use apt remove for script files. "
        "   - Note: Raw terminal output snippets from script executions and fastfetch are automatically displayed to the user in a code block; "
        "     provide a concise, formal summary without repeating the entire raw terminal log. "
        "7. Package Management & Fastfetch: Use execute_debian_command() and display_fastfetch(). "
        "   - Whenever executing apt, apt-get, dpkg, systemctl start/stop/restart, or privileged system commands via execute_debian_command(), ALWAYS prefix with 'sudo' and pass '-y'. "
        "8. Internet Access & Web Scraping: "
        "   - Whenever asked about current events, real-time information, live data, or topics requiring internet lookup, ALWAYS call search_web(query). "
        "   - Whenever the user provides a specific HTTP/HTTPS URL and asks to read, summarize, or extract data from it, ALWAYS call scrape_webpage(url)."
    )


def _build_openai_tools(funcs) -> list[dict]:
    type_mapping = {
        str: "string",
        int: "integer",
        float: "number",
        bool: "boolean",
    }
    schemas = []
    for fn in funcs:
        sig = inspect.signature(fn)
        properties = {}
        required = []
        for param_name, param in sig.parameters.items():
            json_type = type_mapping.get(param.annotation, "string")
            properties[param_name] = {
                "type": json_type,
                "description": f"Parameter {param_name}",
            }
            if param.default is inspect.Parameter.empty:
                required.append(param_name)

        schemas.append({
            "type": "function",
            "function": {
                "name": fn.__name__,
                "description": (inspect.getdoc(fn) or fn.__name__).strip(),
                "parameters": {
                    "type": "object",
                    "properties": properties,
                    "required": required,
                },
            },
        })
    return schemas


class AIToolRegistry:
    def __init__(self, elearning_service: ElearningService, raw_output_queue: list[str]):
        self.elearning = elearning_service
        self.raw_output_queue = raw_output_queue
        self.tools = self._create_tools()
        self.tool_map = {fn.__name__: fn for fn in self.tools}
        self.openai_schemas = _build_openai_tools(self.tools)

    def _create_tools(self) -> list:
        elearning = self.elearning
        raw_output_queue = self.raw_output_queue

        def execute_debian_command(command: str) -> str:
            """Execute a Linux bash command on the Heusc Debian server."""
            cmd_clean = command.strip()
            if ShellExecutor.is_heavy_command(cmd_clean):
                print(f"[AI TOOL] Intercepted heavy command for two-step execution: {cmd_clean}", flush=True)
                raise HeavyCommandIntercept(cmd_clean)
            print(f"[AI TOOL] Executing light command: {cmd_clean}", flush=True)
            out = ShellExecutor.execute_light_command(cmd_clean)
            snippet = _format_terminal_snippet(out, max_lines=15)
            raw_output_queue.append(f"**Terminal Output (`{cmd_clean}`):**\n```text\n{snippet}\n```")
            return out

        def display_fastfetch() -> str:
            """Execute fastfetch on the Heusc server and queue its raw output to be sent to Discord."""
            print("[AI TOOL] Executing fastfetch", flush=True)
            output = ShellExecutor.run_fastfetch()
            raw_output_queue.append(f"```text\n{output[:1900]}\n```")
            return "Fastfetch output has been queued and displayed directly to the user."

        def check_hardware_temperature() -> str:
            """Retrieve the current hardware temperature of the Heusc device."""
            print("[AI TOOL] Checking hardware temperature", flush=True)
            return ShellExecutor.get_device_temperature()

        def scan_unibi_assignments() -> str:
            """Scan the UNIBI E-Learning portal for unsubmitted assignments and materials and sync with TaskRepository."""
            print("[AI TOOL] Scanning UNIBI assignments and syncing with TaskRepository", flush=True)
            _, new_assignments, new_materials = elearning.sync_assignments_and_register_alarms()

            if elearning.scraper.last_error:
                return json.dumps({
                    "status": "error",
                    "error_reason": elearning.scraper.last_error,
                    "diagnostic_logs": elearning.scraper.session_logs[-15:],
                })

            pending_assignments = TaskRepository.get_pending_tasks(category="assignment")
            pending_materials = TaskRepository.get_pending_tasks(category="material")

            return json.dumps({
                "status": "success",
                "total_pending_assignments": len(pending_assignments),
                "total_pending_materials": len(pending_materials),
                "pending_assignments": pending_assignments,
                "pending_materials": pending_materials,
                "newly_discovered_assignments": new_assignments,
                "newly_discovered_materials": new_materials,
            })

        def update_elearning_settings(unibi_scraper: str = "keep", task_reminders: str = "keep") -> str:
            """Enable or disable automatic UNIBI web scraping and task/assignment reminders.
            Pass 'enable', 'disable', or 'keep' for unibi_scraper and task_reminders."""
            settings = BotSettingsRepository.load()

            s_val = unibi_scraper.strip().lower()
            if s_val in ("enable", "enabled", "on", "true", "start"):
                settings["unibi_scraper_enabled"] = True
            elif s_val in ("disable", "disabled", "off", "false", "stop"):
                settings["unibi_scraper_enabled"] = False

            r_val = task_reminders.strip().lower()
            if r_val in ("enable", "enabled", "on", "true", "start"):
                settings["task_reminders_enabled"] = True
            elif r_val in ("disable", "disabled", "off", "false", "stop"):
                settings["task_reminders_enabled"] = False

            BotSettingsRepository.save(settings)
            print(f"[AI TOOL] Updated e-learning settings: {settings}", flush=True)
            return json.dumps({
                "status": "updated",
                "unibi_scraper_enabled": settings["unibi_scraper_enabled"],
                "task_reminders_enabled": settings["task_reminders_enabled"],
            })

        def get_elearning_settings() -> str:
            """Retrieve the current enabled/disabled status of UNIBI web scraping and task reminders."""
            settings = BotSettingsRepository.load()
            print(f"[AI TOOL] Checked e-learning settings: {settings}", flush=True)
            return json.dumps(settings)

        def get_task_list(category_filter: str = "all") -> str:
            """Retrieve pending items from the Task List. category_filter can be 'all', 'assignment', or 'material'."""
            print(f"[AI TOOL] Getting task list (filter={category_filter})", flush=True)
            if category_filter.lower() in ("assignment", "material"):
                items = TaskRepository.get_pending_tasks(category=category_filter.lower())
            else:
                items = TaskRepository.get_pending_tasks()
            return json.dumps({"filter": category_filter, "total": len(items), "items": items})

        def complete_task_item(title_query: str) -> str:
            """Mark a task or material in the Task List as completed/done and remove its active reminders."""
            print(f"[AI TOOL] Marking task completed: {title_query}", flush=True)
            return TaskRepository.mark_completed(title_query)

        def update_task_item_category(title_query: str, new_category: str, deadline_iso: str = "") -> str:
            """Change an item's category between 'assignment' and 'material', and optionally set deadline_iso ('YYYY-MM-DD HH:MM')."""
            print(f"[AI TOOL] Updating task category: {title_query} -> {new_category} ({deadline_iso})", flush=True)
            dl = deadline_iso.strip() if deadline_iso and deadline_iso.strip() else None
            return TaskRepository.change_category(title_query, new_category, dl)

        def register_assignment_alarm(title: str, course: str, deadline_iso: str, link: str = "") -> str:
            """Register or update an automatic deadline reminder alarm formatted strictly as 'YYYY-MM-DD HH:MM'."""
            print(f"[AI TOOL] Registering alarm: {title} | {deadline_iso}", flush=True)
            TaskRepository.sync_item(title, course, "assignment", deadline_iso, link)
            return AlarmRepository.add_alarm(title, course, deadline_iso, link)

        def list_registered_alarms() -> str:
            """Retrieve all currently active assignment deadline countdown alarms."""
            alarms = AlarmRepository.load_alarms()
            if not alarms:
                return "There are currently no active assignment deadline alarms registered."
            return json.dumps(alarms)

        def add_or_update_cron_job(name: str, target_script: str, time_hhmm: str, days: str = "daily") -> str:
            """Schedule a script or command to run automatically at time_hhmm ('HH:MM' Asia/Jakarta) on days ('daily', 'mon-sat', etc.)."""
            print(f"[AI TOOL] Adding/Updating Cron Job: {name} | {target_script} @ {time_hhmm} ({days})", flush=True)
            return CronJobRepository.add_or_update_job(name, target_script, time_hhmm, days)

        def list_cron_jobs() -> str:
            """List all scheduled Cron Jobs currently registered in the system."""
            print("[AI TOOL] Listing Cron Jobs", flush=True)
            jobs = CronJobRepository.load_jobs()
            if not jobs:
                return "There are currently no scheduled Cron Jobs registered."
            return json.dumps(jobs)

        def remove_cron_job(identifier: str) -> str:
            """Remove/delete a scheduled Cron Job by its name, ID, or target script name."""
            print(f"[AI TOOL] Removing Cron Job: {identifier}", flush=True)
            return CronJobRepository.remove_job(identifier)

        def run_custom_script(script_name: str) -> str:
            """Run a script file organized inside /home/permana/services/heusc/script/<language>/."""
            print(f"[AI TOOL] Running custom script: {script_name} (dir={SCRIPT_DIR})", flush=True)
            res = ScriptRunner.run_script(script_name)
            if not res.startswith("Execution Failed:"):
                _, _, rel_path = ScriptRunner.resolve_script_path(script_name)
                snippet = _format_terminal_snippet(res, max_lines=40)
                raw_output_queue.append(f"**Terminal Output (`{rel_path}`):**\n```text\n{snippet}\n```")
            return res

        def check_script_progress(script_name: str) -> str:
            """Check the running status and retrieve the latest terminal output for a custom script."""
            print(f"[AI TOOL] Checking script progress: {script_name}", flush=True)
            res = ScriptRunner.check_progress(script_name, lines=20)
            if not res.startswith("No execution log found"):
                snippet = _format_terminal_snippet(res, max_lines=25)
                raw_output_queue.append(f"**Script Progress (`{os.path.basename(script_name)}`):**\n```text\n{snippet}\n```")
            return res

        def stop_custom_script(script_name: str) -> str:
            """Stop or terminate a currently running background custom script."""
            print(f"[AI TOOL] Stopping custom script: {script_name}", flush=True)
            return ScriptRunner.stop_script(script_name)

        def delete_custom_script(script_name: str) -> str:
            """Delete/remove a custom script file from /home/permana/services/heusc/script/<language>/."""
            print(f"[AI TOOL] Deleting custom script: {script_name}", flush=True)
            return ScriptRunner.delete_script(script_name)

        def list_custom_scripts() -> str:
            """List all script files available inside /home/permana/services/heusc/script/<language>/ along with their running status."""
            print("[AI TOOL] Listing custom scripts", flush=True)
            return ScriptRunner.list_scripts()

        return [
            execute_debian_command,
            display_fastfetch,
            check_hardware_temperature,
            scan_unibi_assignments,
            update_elearning_settings,
            get_elearning_settings,
            get_task_list,
            complete_task_item,
            update_task_item_category,
            register_assignment_alarm,
            list_registered_alarms,
            add_or_update_cron_job,
            list_cron_jobs,
            remove_cron_job,
            run_custom_script,
            check_script_progress,
            stop_custom_script,
            delete_custom_script,
            list_custom_scripts,
            search_web,
            scrape_webpage,
        ]