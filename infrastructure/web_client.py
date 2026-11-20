"""Internet lookup and readable webpage content extraction."""

import json
import re
from urllib.parse import urlparse
import requests
from bs4 import BeautifulSoup
from ddgs import DDGS

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9,id;q=0.8",
}

MAX_SCRAPE_CHARS = 4500


def search_web(query: str, max_results: int = 5) -> str:
    """Search the internet for up-to-date information, news, documentation, or general facts."""
    clean_query = (query or "").strip()
    if not clean_query:
        return json.dumps({"status": "error", "error_reason": "Search query cannot be empty."})

    try:
        limit = max(1, min(int(max_results), 8))
    except (ValueError, TypeError):
        limit = 5

    print(f"[AI TOOL] Searching web for: {clean_query} (max_results={limit})", flush=True)
    try:
        results = []
        with DDGS() as ddgs:
            for item in ddgs.text(clean_query, max_results=limit):
                results.append({
                    "title": item.get("title", "").strip(),
                    "url": item.get("href", "").strip(),
                    "snippet": item.get("body", "").strip(),
                })

        if not results:
            return json.dumps({
                "status": "empty",
                "query": clean_query,
                "message": "No web search results were returned for this query.",
            })

        return json.dumps({
            "status": "success",
            "query": clean_query,
            "total_results": len(results),
            "results": results,
        }, ensure_ascii=False)
    except Exception as e:
        return json.dumps({
            "status": "error",
            "query": clean_query,
            "error_reason": str(e),
        })


def scrape_webpage(url: str) -> str:
    """Fetch and extract readable main text content from a specific HTTP/HTTPS webpage URL."""
    target_url = (url or "").strip()
    parsed = urlparse(target_url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return json.dumps({
            "status": "error",
            "error_reason": "Invalid URL. Please provide a valid http:// or https:// address.",
        })

    print(f"[AI TOOL] Scraping webpage: {target_url}", flush=True)
    try:
        resp = requests.get(target_url, headers=DEFAULT_HEADERS, timeout=20)
        resp.raise_for_status()

        content_type = resp.headers.get("Content-Type", "").lower()
        if "text/html" not in content_type and "text/plain" not in content_type and "application/xhtml" not in content_type:
            return json.dumps({
                "status": "error",
                "url": target_url,
                "error_reason": f"Unsupported content type: {content_type}",
            })

        soup = BeautifulSoup(resp.text, "html.parser")
        page_title = soup.title.string.strip() if soup.title and soup.title.string else "Untitled Page"

        for tag in soup(["script", "style", "noscript", "svg", "nav", "footer", "header", "aside", "form", "iframe"]):
            tag.decompose()

        main_container = soup.find("article") or soup.find("main") or soup.body or soup
        raw_text = main_container.get_text(separator="\n")

        cleaned_lines = [re.sub(r"\s+", " ", line).strip() for line in raw_text.splitlines()]
        cleaned_lines = [line for line in cleaned_lines if line]
        full_text = "\n".join(cleaned_lines)

        truncated = False
        if len(full_text) > MAX_SCRAPE_CHARS:
            full_text = full_text[:MAX_SCRAPE_CHARS] + "\n... [Content truncated to fit context limit]"
            truncated = True

        return json.dumps({
            "status": "success",
            "url": target_url,
            "title": page_title,
            "truncated": truncated,
            "content": full_text,
        }, ensure_ascii=False)
    except Exception as e:
        return json.dumps({
            "status": "error",
            "url": target_url,
            "error_reason": str(e),
        })
