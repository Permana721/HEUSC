"""UNIBI Eureka & Moodle E-Learning portal scraper."""

import os
import re
import traceback
from datetime import datetime
import requests
from bs4 import BeautifulSoup
from config.settings import (
    FAILED_HTML_DUMP,
    JAKARTA_TZ,
    SCRAPER_LOG_FILE,
    UNIBI_NPM,
    UNIBI_PASSWORD,
)


class UnibiScraper:
    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": (
                "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
            )
        })
        self.login_url = "https://eureka.unibi.ac.id/login/aksi_login"
        self.dashboard_url = "https://eureka.unibi.ac.id/mahasiswa/dashboard"
        self.moodle_login_url = "https://el.unibi.ac.id/login/index.php"
        self.elearning_url = "https://el.unibi.ac.id/my/"
        self.moodle_base = "https://el.unibi.ac.id"
        self.last_error = None
        self.session_logs: list[str] = []

    def _log(self, level: str, message: str) -> None:
        timestamp = datetime.now(JAKARTA_TZ).strftime("%Y-%m-%d %H:%M:%S WIB")
        formatted = f"[{timestamp}] [SCRAPER-{level}] {message}"
        print(formatted, flush=True)
        self.session_logs.append(formatted)
        try:
            with open(SCRAPER_LOG_FILE, "a", encoding="utf-8") as f:
                f.write(formatted + "\n")
        except Exception:
            pass

    def _dump_failed_html(self, step_name: str, response) -> None:
        try:
            soup = BeautifulSoup(response.text, "html.parser")
            title = soup.title.get_text(strip=True) if soup.title else "No Title"

            alerts = []
            for err_elem in soup.find_all(["div", "span", "p"], class_=re.compile(r"alert|error|danger|warning", re.I)):
                txt = err_elem.get_text(" ", strip=True)
                if txt and txt not in alerts:
                    alerts.append(txt[:150])

            inputs = [f"{inp.get('name')}({inp.get('type')})" for inp in soup.find_all("input") if inp.get("name")]

            self._log("DEBUG", f"[{step_name}] Final URL: {response.url} | Status: {response.status_code}")
            self._log("DEBUG", f"[{step_name}] Page Title: '{title}'")
            self._log("DEBUG", f"[{step_name}] Active Cookies: {list(self.session.cookies.get_dict().keys())}")
            if alerts:
                self._log("WARN", f"[{step_name}] HTML Alert Messages: {alerts}")
            if inputs:
                self._log("DEBUG", f"[{step_name}] Detected Form Inputs: {inputs}")

            with open(FAILED_HTML_DUMP, "w", encoding="utf-8") as f:
                f.write(f"<!-- DUMP STEP: {step_name} | URL: {response.url} | STATUS: {response.status_code} -->\n")
                f.write(response.text)
            self._log("INFO", f"Saved failed HTML snapshot to {FAILED_HTML_DUMP}")
        except Exception as e:
            self._log("ERROR", f"Failed to dump diagnostic HTML: {e}")

    def get_recent_logs(self, lines: int = 25) -> str:
        if not os.path.exists(SCRAPER_LOG_FILE):
            return "Log file scraper_debug.log is not available yet."
        try:
            with open(SCRAPER_LOG_FILE, "r", encoding="utf-8") as f:
                all_lines = f.readlines()
            return "".join(all_lines[-lines:])
        except Exception as e:
            return f"Failed to read log file: {e}"

    def login(self):
        self.session_logs.clear()
        self.last_error = None

        if not UNIBI_NPM or not UNIBI_PASSWORD:
            self.last_error = "UNIBI_NPM or UNIBI_PASSWORD is not configured in .env."
            self._log("ERROR", self.last_error)
            return None

        self._log("INFO", "=== STARTING MOODLE E-LEARNING AUTHENTICATION ===")

        try:
            sso_username = UNIBI_NPM
            sso_password = f"{UNIBI_NPM}jh"

            try:
                self.session.get("https://eureka.unibi.ac.id/", timeout=12)
                login_payload = {
                    "u_username": UNIBI_NPM,
                    "u_password": UNIBI_PASSWORD,
                    "npm": UNIBI_NPM,
                    "password": UNIBI_PASSWORD,
                }
                self.session.post(self.login_url, data=login_payload, timeout=12, allow_redirects=True)
                dash_resp = self.session.get(self.dashboard_url, timeout=12, allow_redirects=True)
                dash_soup = BeautifulSoup(dash_resp.text, "html.parser")
                form1 = dash_soup.find("form", id="form1")
                if form1:
                    u_inp = form1.find("input", {"name": "username"})
                    p_inp = form1.find("input", {"name": "password"})
                    if u_inp and u_inp.get("value"):
                        sso_username = u_inp.get("value")
                    if p_inp and p_inp.get("value"):
                        sso_password = p_inp.get("value")
                    self._log("INFO", f"Step 1: Extracted #form1 credentials from Eureka Dashboard (user={sso_username}).")
                else:
                    self._log("INFO", f"Step 1: Using direct #form1 fallback credentials (user={sso_username}).")
            except Exception as e:
                self._log("WARN", f"Step 1 Warning (bypassing Eureka directly to Moodle): {e}")

            init_moodle = self.session.get(self.moodle_login_url, timeout=25, allow_redirects=True)
            moodle_soup = BeautifulSoup(init_moodle.text, "html.parser")
            token_inp = moodle_soup.find("input", {"name": "logintoken"})

            moodle_payload = {
                "username": sso_username,
                "password": sso_password,
            }
            if token_inp and token_inp.get("value"):
                moodle_payload["logintoken"] = token_inp.get("value")

            self._log("INFO", f"Step 2: Sending login POST request to {self.moodle_login_url} (keys={list(moodle_payload.keys())})")
            post_resp = self.session.post(
                self.moodle_login_url,
                data=moodle_payload,
                headers={"Referer": "https://eureka.unibi.ac.id/"},
                timeout=25,
                allow_redirects=True,
            )
            redirect_chain = [r.url for r in post_resp.history] + [post_resp.url]
            self._log("INFO", f"Step 2 Redirects: {' -> '.join(redirect_chain)}")

            if "/my" not in post_resp.url:
                my_resp = self.session.get(self.elearning_url, timeout=25, allow_redirects=True)
            else:
                my_resp = post_resp

            self._log("INFO", f"Step 3: Accessing /my/ -> Final URL: {my_resp.url} | Status: {my_resp.status_code}")

            if "logout.php" in my_resp.text or "sesskey" in my_resp.text:
                sesskey = self._extract_sesskey(my_resp.text)
                self._log("INFO", f"Step 4 Success: Moodle authentication succeeded (sesskey={sesskey}).")
                return my_resp.text

            self.last_error = f"Authentication rejected by Moodle (Final URL: `{my_resp.url}`)."
            self._log("ERROR", self.last_error)
            self._dump_failed_html("MOODLE_DIRECT_POST_FAILED", my_resp)
            return None

        except Exception as e:
            self.last_error = f"Login exception: {e}"
            self._log("ERROR", f"{self.last_error}\n{traceback.format_exc()}")
            return None

    def _extract_sesskey(self, html_text: str):
        match = re.search(r'"sesskey"\s*:\s*"([^"]+)"', html_text)
        if match:
            return match.group(1)
        match_url = re.search(r"sesskey=([a-zA-Z0-9]+)", html_text)
        return match_url.group(1) if match_url else None

    def _get_enrolled_courses(self, my_html: str) -> dict[str, str]:
        courses: dict[str, str] = {}
        sesskey = self._extract_sesskey(my_html)

        if sesskey:
            ajax_url = f"{self.moodle_base}/lib/ajax/service.php?sesskey={sesskey}&info=core_course_get_enrolled_courses_by_timeline_classification"
            payload = [{
                "index": 0,
                "methodname": "core_course_get_enrolled_courses_by_timeline_classification",
                "args": {
                    "offset": 0,
                    "limit": 0,
                    "classification": "all",
                    "sort": "fullname",
                    "customfieldname": "",
                    "customfieldvalue": "",
                },
            }]
            try:
                resp = self.session.post(ajax_url, json=payload, timeout=20)
                data = resp.json()
                if isinstance(data, list) and data and not data[0].get("error"):
                    course_list = data[0].get("data", {}).get("courses", [])
                    self._log("INFO", f"Moodle AJAX returned {len(course_list)} enrolled course(s).")
                    for c in course_list:
                        c_url = c.get("viewurl") or f"{self.moodle_base}/course/view.php?id={c.get('id')}"
                        c_name = c.get("fullname") or f"Course {c.get('id')}"
                        courses[c_url] = c_name
                else:
                    self._log("WARN", f"Moodle AJAX responded with empty/error payload: {str(data)[:200]}")
            except Exception as e:
                self._log("WARN", f"Failed to fetch enrolled courses via AJAX: {e}")

        soup = BeautifulSoup(my_html, "html.parser")
        for a in soup.find_all("a", href=re.compile(r"/course/view\.php\?id=\d+")):
            href = a["href"].split("#")[0]
            if not href.startswith("http"):
                href = self.moodle_base + "/" + href.lstrip("/")
            name = a.get_text(strip=True)
            if href not in courses and name and len(name) > 3:
                courses[href] = name

        self._log("INFO", f"Total courses queued for scanning: {len(courses)}")
        return courses

    def get_assignments(self) -> list[dict]:
        my_html = self.login()
        if not my_html:
            return []

        pending_items = []
        seen_keys = set()

        try:
            courses = self._get_enrolled_courses(my_html)
            if not courses:
                self.last_error = "Moodle login succeeded, but no enrolled courses were detected."
                self._log("WARN", self.last_error)

            for course_url, course_name in courses.items():
                try:
                    c_resp = self.session.get(course_url, timeout=20)
                    c_soup = BeautifulSoup(c_resp.text, "html.parser")

                    h1 = c_soup.find("h1")
                    if h1 and h1.get_text(strip=True):
                        course_name = h1.get_text(strip=True)

                    activity_elements = c_soup.find_all(["li", "div"], class_=re.compile(r"\bactivity\b|\bactivity-item\b"))
                    course_pending_count = 0

                    for act in activity_elements:
                        if act.name == "div" and act.find_parent("li", class_=re.compile(r"\bactivity\b")):
                            continue

                        act_html_lower = str(act).lower()
                        act_text = act.get_text(" ", strip=True)
                        act_text_lower = act_text.lower()

                        has_mark_as_done = (
                            "mark as done" in act_text_lower
                            or "tandai sebagai selesai" in act_text_lower
                            or 'data-toggletype="manual:mark-done"' in act_html_lower
                        )
                        has_todo_badge = (
                            "to do:" in act_text_lower
                            or "harus dilakukan:" in act_text_lower
                            or "belum dikumpulkan" in act_text_lower
                        )

                        if not has_mark_as_done and not has_todo_badge:
                            continue

                        name_elem = (
                            act.find("span", class_="instancename")
                            or act.find("div", class_="activityname")
                            or act.find("a", class_="aalink")
                        )
                        if not name_elem:
                            continue

                        for hidden in name_elem.find_all("span", class_="accesshide"):
                            hidden.decompose()

                        title = name_elem.get_text(" ", strip=True)
                        if not title:
                            continue

                        link_elem = act.find("a", class_="aalink", href=True) or act.find("a", href=True)
                        item_link = link_elem["href"] if link_elem else course_url

                        deadline_str = "No Deadline (Material/Activity)"
                        date_match = re.search(
                            r"(?:Due|Opened|Closes|Tenggat|Batas waktu)\s*:\s*([A-Za-z0-9,\s:]+)",
                            act_text,
                            re.IGNORECASE,
                        )
                        if date_match:
                            deadline_str = date_match.group(1).strip()
                        elif "/mod/assign/" in item_link:
                            try:
                                assign_resp = self.session.get(item_link, timeout=15)
                                assign_text = BeautifulSoup(assign_resp.text, "html.parser").get_text(" ", strip=True)
                                if "submitted for grading" in assign_text.lower() or "telah dikumpulkan" in assign_text.lower():
                                    continue
                                d_match = re.search(
                                    r"(?:Due date|Cut-off date|Tenggat waktu)\s*:?\s*([A-Za-z]+,\s*\d+\s+[A-Za-z]+\s+\d{4},?\s*\d{1,2}:\d{2}\s*(?:AM|PM)?)",
                                    assign_text,
                                    re.IGNORECASE,
                                )
                                if d_match:
                                    deadline_str = d_match.group(1).strip()
                            except Exception:
                                pass

                        unique_key = f"{course_name}::{title}".lower()
                        if unique_key in seen_keys:
                            continue
                        seen_keys.add(unique_key)

                        course_pending_count += 1
                        pending_items.append({
                            "title": title,
                            "course": course_name,
                            "deadline": deadline_str,
                            "link": item_link,
                            "status": "Pending (Mark as done / To do)",
                        })

                    self._log("INFO", f"Scanned '{course_name}': {course_pending_count} pending item(s).")
                except Exception as ce:
                    self._log("WARN", f"Failed to scan course '{course_name}': {ce}")

            self._log("INFO", f"=== SCAN COMPLETED: Total {len(pending_items)} pending item(s) ===")
            return pending_items
        except Exception as e:
            self.last_error = f"Failed to process assignments: {e}"
            self._log("ERROR", f"{self.last_error}\n{traceback.format_exc()}")
            return []
