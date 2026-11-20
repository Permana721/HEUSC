"""Business logic for UNIBI E-Learning deadline normalization, classification, and syncing."""

import re
from datetime import datetime
from infrastructure.storage import AlarmRepository, TaskRepository
from infrastructure.unibi_scraper import UnibiScraper


def normalize_deadline(raw_deadline: str) -> str | None:
    if not raw_deadline:
        return None

    raw_lower = raw_deadline.lower()
    if "tanpa tenggat" in raw_lower or "no deadline" in raw_lower:
        return None

    cleaned = raw_deadline.strip()
    for prefix in ["Due:", "Due", "Tenggat:", "Tenggat", "Batas Waktu:", "Opened:", "Closes:"]:
        if cleaned.lower().startswith(prefix.lower()):
            cleaned = cleaned[len(prefix):].strip()

    id_months = {
        "januari": "January", "februari": "February", "maret": "March",
        "april": "April", "mei": "May", "juni": "June", "juli": "July",
        "agustus": "August", "september": "September", "oktober": "October",
        "november": "November", "desember": "December",
        "agu": "Aug", "okt": "Oct", "des": "Dec",
    }
    cleaned_lower = cleaned.lower()
    for id_m, en_m in id_months.items():
        cleaned_lower = re.sub(rf"\b{id_m}\b", en_m, cleaned_lower)

    cleaned_title = cleaned_lower.title()

    if "," in cleaned_title:
        parts = [p.strip() for p in cleaned_title.split(",")]
        if len(parts) >= 2 and not any(char.isdigit() for char in parts[0]):
            cleaned_title = ", ".join(parts[1:])

    date_formats = [
        "%Y-%m-%d %H:%M",
        "%Y-%m-%d %H:%M:%S",
        "%d-%m-%Y %H:%M",
        "%d/%m/%Y %H:%M",
        "%d %B %Y, %H:%M",
        "%d %B %Y %H:%M",
        "%d %b %Y, %H:%M",
        "%d %b %Y %H:%M",
        "%d %B %Y, %I:%M %p",
        "%d %b %Y, %I:%M %p",
        "%Y-%m-%d",
        "%d %B %Y",
        "%d %b %Y",
    ]

    for fmt in date_formats:
        try:
            dt = datetime.strptime(cleaned_title, fmt)
            if "%H" not in fmt and "%I" not in fmt:
                dt = dt.replace(hour=23, minute=59)
            return dt.strftime("%Y-%m-%d %H:%M")
        except ValueError:
            continue

    return None


def classify_elearning_item(task: dict, iso_deadline: str | None) -> str:
    raw_deadline = task.get("deadline", "").strip()
    raw_lower = raw_deadline.lower()
    link = task.get("link", "").lower()
    title = task.get("title", "").lower()

    has_deadline = bool(iso_deadline) or (
        raw_deadline and "tanpa tenggat" not in raw_lower and "no deadline" not in raw_lower
    )
    is_assign_or_quiz_url = "/mod/assign/" in link or "/mod/quiz/" in link
    has_task_keyword = any(
        kw in title for kw in ["tugas", "quiz", "kuis", "ujian", "uts", "uas", "latihan", "assignment", "exam", "test"]
    )

    if has_deadline or is_assign_or_quiz_url or has_task_keyword:
        return "assignment"
    return "material"


class ElearningService:
    def __init__(self, scraper: UnibiScraper):
        self.scraper = scraper

    def sync_assignments_and_register_alarms(self) -> tuple[list[dict], list[dict], list[dict]]:
        scraped_items = self.scraper.get_assignments()
        if not scraped_items:
            return [], [], []

        new_assignments = []
        new_materials = []

        for item in scraped_items:
            title = item.get("title", "Untitled Item").strip()
            course = item.get("course", "General Course").strip()
            raw_deadline = item.get("deadline", "").strip()
            link = item.get("link", "")

            iso_deadline = normalize_deadline(raw_deadline)
            category = classify_elearning_item(item, iso_deadline)

            item["deadline_iso"] = iso_deadline
            item["category"] = category

            raw_lower = raw_deadline.lower()
            has_no_dl = "tanpa tenggat" in raw_lower or "no deadline" in raw_lower
            display_deadline = iso_deadline if iso_deadline else (None if has_no_dl else raw_deadline)

            is_new, stored_task = TaskRepository.sync_item(
                title=title,
                course=course,
                category=category,
                deadline=display_deadline,
                link=link,
            )

            if stored_task.get("status") == "completed":
                continue

            effective_category = stored_task.get("category", category)
            item["category"] = effective_category

            if is_new:
                if effective_category == "assignment":
                    new_assignments.append(stored_task)
                else:
                    new_materials.append(stored_task)

            if effective_category == "assignment" and iso_deadline:
                AlarmRepository.add_alarm(title, course, iso_deadline, link)

        pending_tasks = TaskRepository.get_pending_tasks()
        active_scraped = [
            i for i in scraped_items
            if any(
                t["title"].lower() == i["title"].lower() and t["course"].lower() == i["course"].lower()
                for t in pending_tasks
            )
        ]
        return active_scraped, new_assignments, new_materials
