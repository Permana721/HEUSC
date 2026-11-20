"""JSON-backed persistence repositories for settings, alarms, tasks, and cron jobs."""

import json
import os
from datetime import datetime
from config.settings import (
    ALARMS_FILE_PATH,
    CRON_JOBS_FILE_PATH,
    SETTINGS_FILE_PATH,
    TASK_LIST_FILE_PATH,
    now_wib_str,
)


class BotSettingsRepository:
    DEFAULT_SETTINGS = {
        "unibi_scraper_enabled": True,
        "task_reminders_enabled": True,
    }

    @classmethod
    def load(cls) -> dict:
        if not os.path.exists(SETTINGS_FILE_PATH):
            cls.save(cls.DEFAULT_SETTINGS.copy())
            return cls.DEFAULT_SETTINGS.copy()
        try:
            with open(SETTINGS_FILE_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            merged = cls.DEFAULT_SETTINGS.copy()
            merged.update(data)
            return merged
        except Exception as e:
            print(f"[WARN] Failed to read bot_settings.json: {e}", flush=True)
            return cls.DEFAULT_SETTINGS.copy()

    @classmethod
    def save(cls, settings: dict) -> None:
        with open(SETTINGS_FILE_PATH, "w", encoding="utf-8") as f:
            json.dump(settings, f, indent=2)


class AlarmRepository:
    @staticmethod
    def load_alarms() -> list[dict]:
        if not os.path.exists(ALARMS_FILE_PATH):
            return []
        try:
            with open(ALARMS_FILE_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            valid_alarms = []
            for a in data:
                try:
                    datetime.strptime(a.get("deadline", ""), "%Y-%m-%d %H:%M")
                    valid_alarms.append(a)
                except ValueError:
                    continue
            return valid_alarms
        except Exception:
            return []

    @staticmethod
    def save_alarms(alarms: list[dict]) -> None:
        with open(ALARMS_FILE_PATH, "w", encoding="utf-8") as f:
            json.dump(alarms, f, indent=4)

    @classmethod
    def add_alarm(cls, title: str, course: str, deadline_iso: str, link: str = "") -> str:
        try:
            datetime.strptime(deadline_iso, "%Y-%m-%d %H:%M")
        except ValueError:
            return "Invalid date format. Required format: YYYY-MM-DD HH:MM"

        alarms = cls.load_alarms()
        for alarm in alarms:
            if alarm["title"].lower() == title.lower() and (not course or alarm["course"].lower() == course.lower()):
                alarm["deadline"] = deadline_iso
                if link:
                    alarm["link"] = link
                cls.save_alarms(alarms)
                return f"Alarm for '{title}' updated with deadline {deadline_iso} WIB."

        alarms.append({
            "title": title,
            "course": course,
            "deadline": deadline_iso,
            "link": link,
            "notified_stages": [],
        })
        cls.save_alarms(alarms)
        return f"Alarm successfully registered for '{title}' ({course}) with deadline {deadline_iso} WIB."

    @classmethod
    def remove_alarm(cls, title_query: str) -> bool:
        alarms = cls.load_alarms()
        q = title_query.strip().lower()
        new_alarms = [a for a in alarms if q not in a.get("title", "").lower()]
        if len(new_alarms) != len(alarms):
            cls.save_alarms(new_alarms)
            return True
        return False


class TaskRepository:
    @staticmethod
    def load_tasks() -> list[dict]:
        if not os.path.exists(TASK_LIST_FILE_PATH):
            return []
        try:
            with open(TASK_LIST_FILE_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return []

    @staticmethod
    def save_tasks(tasks: list[dict]) -> None:
        with open(TASK_LIST_FILE_PATH, "w", encoding="utf-8") as f:
            json.dump(tasks, f, indent=4)

    @classmethod
    def sync_item(
        cls,
        title: str,
        course: str,
        category: str,
        deadline: str = None,
        link: str = "",
    ) -> tuple[bool, dict]:
        tasks = cls.load_tasks()
        for t in tasks:
            if t["title"].lower() == title.lower() and t["course"].lower() == course.lower():
                if deadline and not t.get("deadline"):
                    t["deadline"] = deadline
                    t["category"] = "assignment"
                    cls.save_tasks(tasks)
                return False, t

        new_task = {
            "title": title,
            "course": course,
            "category": category,
            "deadline": deadline,
            "link": link,
            "status": "pending",
            "created_at": now_wib_str(),
        }
        tasks.append(new_task)
        cls.save_tasks(tasks)
        return True, new_task

    @classmethod
    def get_pending_tasks(cls, category: str = None) -> list[dict]:
        tasks = cls.load_tasks()
        pending = [t for t in tasks if t.get("status", "pending") == "pending"]
        if category:
            pending = [t for t in pending if t.get("category") == category.lower()]
        return pending

    @classmethod
    def mark_completed(cls, title_query: str) -> str:
        tasks = cls.load_tasks()
        q = title_query.strip().lower()
        matched_titles = []

        for t in tasks:
            if t.get("status") == "pending" and (q == t["title"].lower() or q in t["title"].lower()):
                t["status"] = "completed"
                t["completed_at"] = now_wib_str()
                matched_titles.append(f"'{t['title']}' ({t['course']})")
                AlarmRepository.remove_alarm(t["title"])

        if not matched_titles:
            return f"No active pending tasks or materials found matching '{title_query}'."

        cls.save_tasks(tasks)
        return f"Successfully marked as completed and disabled reminders for: {', '.join(matched_titles)}."

    @classmethod
    def change_category(cls, title_query: str, new_category: str, deadline_iso: str = None) -> str:
        new_cat = new_category.strip().lower()
        if new_cat not in ("assignment", "material"):
            return "Invalid category. Please use either 'assignment' or 'material'."

        tasks = cls.load_tasks()
        q = title_query.strip().lower()
        updated = []

        for t in tasks:
            if q == t["title"].lower() or q in t["title"].lower():
                t["category"] = new_cat
                t["status"] = "pending"
                if deadline_iso:
                    t["deadline"] = deadline_iso
                    if new_cat == "assignment":
                        AlarmRepository.add_alarm(t["title"], t["course"], deadline_iso, t.get("link", ""))
                elif new_cat == "material":
                    AlarmRepository.remove_alarm(t["title"])
                updated.append(
                    f"'{t['title']}' -> {new_cat.upper()}" + (f" (Deadline: {deadline_iso})" if deadline_iso else "")
                )

        if not updated:
            return f"Item named '{title_query}' was not found in the Task List."

        cls.save_tasks(tasks)
        return f"Category successfully updated: {', '.join(updated)}."


class CronJobRepository:
    @staticmethod
    def load_jobs() -> list[dict]:
        if not os.path.exists(CRON_JOBS_FILE_PATH):
            return []
        try:
            with open(CRON_JOBS_FILE_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return []

    @staticmethod
    def save_jobs(jobs: list[dict]) -> None:
        with open(CRON_JOBS_FILE_PATH, "w", encoding="utf-8") as f:
            json.dump(jobs, f, indent=4)

    @classmethod
    def add_or_update_job(cls, name: str, target_script: str, time_hhmm: str, days: str = "daily") -> str:
        try:
            dt = datetime.strptime(time_hhmm.strip(), "%H:%M")
            normalized_time = dt.strftime("%H:%M")
        except ValueError:
            return "Invalid time format. Please use 24-hour HH:MM format (e.g. '21:00')."

        jobs = cls.load_jobs()
        clean_name = name.strip()

        for job in jobs:
            if job["name"].lower() == clean_name.lower() or job["target_script"].lower() == target_script.strip().lower():
                job["name"] = clean_name
                job["target_script"] = target_script.strip()
                job["time_hhmm"] = normalized_time
                job["days"] = days.strip().lower()
                job["enabled"] = True
                cls.save_jobs(jobs)
                return f"Cron job '{clean_name}' ({target_script}) has been updated to run at {normalized_time} WIB ({days})."

        new_job = {
            "id": len(jobs) + 1,
            "name": clean_name,
            "target_script": target_script.strip(),
            "time_hhmm": normalized_time,
            "days": days.strip().lower(),
            "enabled": True,
            "last_run_date": None,
        }
        jobs.append(new_job)
        cls.save_jobs(jobs)
        return f"New cron job '{clean_name}' for executing '{target_script}' has been scheduled at {normalized_time} WIB ({days})."

    @classmethod
    def remove_job(cls, identifier: str) -> str:
        jobs = cls.load_jobs()
        q = identifier.strip().lower()
        remaining = []
        removed = []

        for job in jobs:
            if q == str(job.get("id")) or q in job["name"].lower() or q in job["target_script"].lower():
                removed.append(f"{job['name']} ({job['target_script']} @ {job['time_hhmm']} WIB)")
            else:
                remaining.append(job)

        if not removed:
            return f"No scheduled cron job found matching '{identifier}'."

        cls.save_jobs(remaining)
        return f"Cron job successfully removed: {', '.join(removed)}."
