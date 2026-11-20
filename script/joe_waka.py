#!/usr/bin/env python3
import os
import re
import json
import base64
import urllib.parse
import urllib.request
import urllib.error
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

GITHUB_USERNAME = "zentarouu"   
GITHUB_REPO = "zentarouu"      
GITHUB_TOKEN = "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"     
README_PATH = "README.md"

WAKAPI_HOST = "https://wakatime.permanasd.my.id"         
WAKAPI_API_KEY = "bdbd6aeb-ce2d-4bc4-b068-590ff927298e"
STATS_RANGE = "all_time"

JAKARTA_TZ = ZoneInfo("Asia/Jakarta")


def make_braille_bar(percent, length=25):
    filled = int(round((percent / 100.0) * length))
    filled = max(0, min(length, filled))
    return ("⣿" * filled) + ("⣀" * (length - filled))


def format_seconds(seconds):
    seconds = int(round(seconds))
    hours, rem = divmod(seconds, 3600)
    mins = rem // 60
    return f"{hours} hrs {mins} mins"


def format_language_table(languages, include_code_fence=False):
    if not languages:
        if include_code_fence:
            return "```text\nNo coding activity recorded yet.\n```"
        return "No coding activity recorded."

    lines = ["```text"] if include_code_fence else []
    for lang in languages[:5]:
        name = lang.get("name", "Other")[:12].ljust(12)
        text_time = lang.get("text", "0 hrs 0 mins").ljust(16)
        percent = float(lang.get("percent", 0.0))
        bar = make_braille_bar(percent, 25)
        lines.append(f"{name} {text_time} {bar}  {percent:05.2f} %")
    if include_code_fence:
        lines.append("```")
    return "\n".join(lines)


def parse_response_languages(res):
    if "data" in res and isinstance(res["data"], dict):
        data = res["data"]
        if "languages" in data and isinstance(data["languages"], list):
            parsed = []
            for item in data["languages"]:
                sec = item.get("total_seconds")
                if sec is not None:
                    text = format_seconds(sec)
                else:
                    raw_text = item.get("text", "0 hrs 0 mins")
                    text = f"0 hrs {raw_text}" if "hr" not in raw_text else raw_text
                parsed.append({
                    "name": item.get("name", "Unknown"),
                    "text": text,
                    "percent": float(item.get("percent", 0.0))
                })
            return parsed

    if "languages" in res and isinstance(res["languages"], list):
        raw_langs = res["languages"]
        total_sec = sum(item.get("total", 0) for item in raw_langs)
        parsed = []
        for item in raw_langs:
            sec = item.get("total", 0)
            pct = (sec / total_sec * 100.0) if total_sec > 0 else 0.0
            parsed.append({
                "name": item.get("key", "Unknown"),
                "text": format_seconds(sec),
                "percent": pct
            })
        return parsed

    return None


def extract_total_seconds(res):
    if not isinstance(res, dict):
        return None

    if "cumulative_total" in res and isinstance(res["cumulative_total"], dict):
        if "seconds" in res["cumulative_total"]:
            return float(res["cumulative_total"]["seconds"])

    if "data" in res:
        data = res["data"]
        if isinstance(data, list):
            return float(sum(
                item.get("grand_total", {}).get("total_seconds", 0.0)
                for item in data if isinstance(item, dict)
            ))
        if isinstance(data, dict):
            if "total_seconds" in data:
                return float(data["total_seconds"])
            if "languages" in data and isinstance(data["languages"], list):
                return float(sum(item.get("total_seconds", 0.0) for item in data["languages"]))

    if "languages" in res and isinstance(res["languages"], list):
        return float(sum(item.get("total", 0.0) for item in res["languages"]))

    return None


def extract_daily_languages(res):
    if not isinstance(res, dict):
        return []

    raw_list = []
    if "data" in res:
        data = res["data"]
        if isinstance(data, list) and len(data) > 0:
            lang_totals = {}
            for day_entry in data:
                if isinstance(day_entry, dict):
                    for item in day_entry.get("languages", []):
                        name = item.get("name") or item.get("key") or "Unknown"
                        sec = float(item.get("total_seconds") or item.get("total") or 0.0)
                        lang_totals[name] = lang_totals.get(name, 0.0) + sec
            raw_list = [{"name": k, "total_seconds": v} for k, v in lang_totals.items()]
        elif isinstance(data, dict):
            raw_list = data.get("languages", [])
    elif "languages" in res:
        raw_list = res["languages"]

    parsed = []
    total_all_sec = sum(float(item.get("total_seconds") or item.get("total") or 0.0) for item in raw_list)
    for item in raw_list:
        name = item.get("name") or item.get("key") or "Unknown"
        total_sec = float(item.get("total_seconds") or item.get("total") or 0.0)
        pct = float(item.get("percent")) if item.get("percent") is not None else (
            (total_sec / total_all_sec * 100.0) if total_all_sec > 0 else 0.0
        )
        parsed.append({
            "name": name,
            "total_seconds": total_sec,
            "text": format_seconds(total_sec),
            "percent": pct
        })

    parsed.sort(key=lambda x: x["total_seconds"], reverse=True)
    return parsed


def request_wakapi_urls(urls):
    encoded_key = base64.b64encode(WAKAPI_API_KEY.encode("utf-8")).decode("utf-8")
    last_error = ""

    for url in urls:
        for auth_header in [f"Basic {encoded_key}", f"Bearer {WAKAPI_API_KEY}"]:
            try:
                req = urllib.request.Request(url, headers={
                    "Authorization": auth_header,
                    "Accept": "application/json",
                    "User-Agent": "Amadeus-Wakapi-Updater"
                })
                with urllib.request.urlopen(req, timeout=10) as resp:
                    yield json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as e:
                last_error = f"{url} -> HTTP {e.code}: {e.reason}"
            except Exception as e:
                last_error = f"{url} -> {str(e)}"

    if last_error:
        raise RuntimeError(f"Failed to fetch data from the Wakapi server. Details: {last_error}")


def fetch_wakapi_stats():
    base_host = WAKAPI_HOST.rstrip("/")
    urls = [
        f"{base_host}/api/compat/wakatime/v1/users/current/stats/{STATS_RANGE}",
        f"{base_host}/api/summary?interval={STATS_RANGE}",
        f"{base_host}/api/v1/users/current/stats/{STATS_RANGE}"
    ]

    for res in request_wakapi_urls(urls):
        langs = parse_response_languages(res)
        if langs is not None:
            return langs

    raise RuntimeError("Failed to parse language statistics from the Wakapi server.")


def fetch_daily_data(date_str, interval_alias):
    base_host = WAKAPI_HOST.rstrip("/")
    start_iso = urllib.parse.quote(f"{date_str}T00:00:00+07:00")
    end_iso = urllib.parse.quote(f"{date_str}T23:59:59+07:00")

    urls = [
        f"{base_host}/api/compat/wakatime/v1/users/current/summaries?start={date_str}&end={date_str}&timezone=Asia%2FJakarta",
        f"{base_host}/api/summary?from={start_iso}&to={end_iso}",
        f"{base_host}/api/compat/wakatime/v1/users/current/stats/{interval_alias}",
        f"{base_host}/api/summary?interval={interval_alias}"
    ]

    for res in request_wakapi_urls(urls):
        sec = extract_total_seconds(res)
        langs = extract_daily_languages(res)
        if sec is not None:
            return sec, langs

    raise RuntimeError(f"Unable to retrieve daily coding data for {date_str}.")


def build_daily_comparison_report():
    now_wib = datetime.now(JAKARTA_TZ)
    today_str = now_wib.strftime("%Y-%m-%d")
    yesterday_str = (now_wib - timedelta(days=1)).strftime("%Y-%m-%d")

    today_sec, today_langs = fetch_daily_data(today_str, "today")
    yesterday_sec, _ = fetch_daily_data(yesterday_str, "yesterday")

    diff_sec = today_sec - yesterday_sec
    diff_text = format_seconds(abs(diff_sec))
    today_fmt = format_seconds(today_sec)
    yesterday_fmt = format_seconds(yesterday_sec)

    if yesterday_sec > 0:
        pct = (abs(diff_sec) / yesterday_sec) * 100.0
        if diff_sec > 0:
            summary = f"Increased by {pct:.2f}% (+{diff_text}) compared to the previous day."
        elif diff_sec < 0:
            summary = f"Decreased by {pct:.2f}% (-{diff_text}) compared to the previous day."
        else:
            summary = "Coding duration is unchanged (0.00%) from the previous day."
    else:
        if today_sec > 0:
            summary = f"New coding activity recorded (+{today_fmt}); 0 hrs 0 mins logged on the previous day."
        else:
            summary = "No coding activity recorded today or on the previous day (0.00%)."

    lang_table = format_language_table(today_langs, include_code_fence=False)

    return (
        "Daily Coding Summary (WIB):\n"
        f"Today     : {today_fmt}\n"
        f"Yesterday : {yesterday_fmt}\n"
        f"Comparison: {summary}\n\n"
        "Daily Language Breakdown (Top 5):\n\n"
        f"{lang_table}"
    )


def format_readme_block(languages):
    return format_language_table(languages, include_code_fence=True)


def format_preview_block(languages):
    return format_language_table(languages, include_code_fence=False)


def sync_github_readme(new_block):
    """
    Check for changes against the remote README.md.
    Returns a tuple: (has_changed: bool, message: str)
    """
    if not GITHUB_TOKEN or "INSERT_" in GITHUB_TOKEN:
        return False, "GitHub access token is not configured. Aborting repository update."

    api_endpoint = f"https://api.github.com/repos/{GITHUB_USERNAME}/{GITHUB_REPO}/contents/{README_PATH}"
    headers = {
        "Authorization": f"Bearer {GITHUB_TOKEN}",
        "Accept": "application/vnd.github+json",
        "User-Agent": "Amadeus-Wakapi-Updater"
    }

    req = urllib.request.Request(api_endpoint, headers=headers)
    with urllib.request.urlopen(req, timeout=15) as resp:
        file_data = json.loads(resp.read().decode("utf-8"))

    sha = file_data["sha"]
    current_content = base64.b64decode(file_data["content"]).decode("utf-8").replace("\r\n", "\n")

    pattern = r"(<!--START_SECTION:waka-->)(.*?)(<!--END_SECTION:waka-->)"
    if not re.search(pattern, current_content, flags=re.DOTALL):
        raise RuntimeError("Target marker <!--START_SECTION:waka--> was not found in README.md.")

    replacement = f"\\1\n{new_block}\n\\3"
    updated_content = re.sub(pattern, replacement, current_content, flags=re.DOTALL)

    if updated_content == current_content:
        return False, "No changes were detected in the WakaTime statistics. No commit or push will be made to the GitHub repository."

    payload = {
        "message": "chore: update Wakapi coding stats from Amadeus",
        "content": base64.b64encode(updated_content.encode("utf-8")).decode("utf-8"),
        "sha": sha
    }
    put_req = urllib.request.Request(
        api_endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers={**headers, "Content-Type": "application/json"},
        method="PUT"
    )
    with urllib.request.urlopen(put_req, timeout=15) as put_resp:
        if put_resp.status in (200, 201):
            return True, "Updated WakaTime statistics have been successfully committed and pushed to README.md on GitHub."
        raise RuntimeError(f"GitHub API returned an unexpected status code: {put_resp.status}")


def main():
    langs = fetch_wakapi_stats()
    readme_block = format_readme_block(langs)

    has_changed, status_message = sync_github_readme(readme_block)
    if not has_changed:
        print(status_message)
        return

    preview_block = format_preview_block(langs)
    print("Stats Preview:\n\n" + preview_block + "\n")

    try:
        comparison = build_daily_comparison_report()
        print(comparison + "\n")
    except Exception as e:
        print(f"[WARN] Daily comparison unavailable: {e}\n")

    print(status_message)


if __name__ == "__main__":
    main()