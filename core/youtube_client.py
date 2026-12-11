"""Resolve the real-world start time of a YouTube live VOD (the time anchor).

Priority:
  1. YouTube Data API `liveStreamingDetails.actualStartTime` (needs API key)
  2. Public watch-page microformat `startTimestamp` (no key)
  3/4. callers may fall back to yt-dlp info.json / event correlation.
"""
from __future__ import annotations

import datetime as _dt
import re
from typing import Optional

import requests

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/122.0 Safari/537.36"
)


def parse_video_id(url_or_id: str) -> str:
    s = url_or_id.strip()
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", s):
        return s
    m = re.search(
        r"(?:v=|/live/|youtu\.be/|/embed/|/shorts/)([A-Za-z0-9_-]{11})", s
    )
    if m:
        return m.group(1)
    raise ValueError(f"Could not parse a YouTube video id from: {url_or_id}")


def _parse_iso(ts: Optional[str]) -> Optional[_dt.datetime]:
    if not ts:
        return None
    try:
        return _dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None


def actual_start_via_api(video_id: str, api_key: str) -> Optional[_dt.datetime]:
    resp = requests.get(
        "https://www.googleapis.com/youtube/v3/videos",
        params={
            "part": "liveStreamingDetails,snippet,contentDetails",
            "id": video_id,
            "key": api_key,
        },
        timeout=30,
    )
    resp.raise_for_status()
    items = resp.json().get("items", [])
    if not items:
        return None
    details = items[0].get("liveStreamingDetails", {})
    return _parse_iso(details.get("actualStartTime"))


def actual_start_via_page(video_id: str) -> Optional[_dt.datetime]:
    resp = requests.get(
        f"https://www.youtube.com/watch?v={video_id}",
        headers={"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"},
        timeout=30,
    )
    resp.raise_for_status()
    m = re.search(r'"startTimestamp":"([^"]+)"', resp.text)
    return _parse_iso(m.group(1)) if m else None


def get_actual_start(
    url_or_id: str, api_key: Optional[str] = None, mode: str = "auto"
) -> Optional[_dt.datetime]:
    """mode: auto | api | page | none"""
    if mode == "none":
        return None
    video_id = parse_video_id(url_or_id)
    if mode in ("api", "auto") and api_key:
        try:
            val = actual_start_via_api(video_id, api_key)
            if val:
                return val
        except Exception:
            pass
    if mode in ("page", "auto"):
        try:
            return actual_start_via_page(video_id)
        except Exception:
            return None
    return None
