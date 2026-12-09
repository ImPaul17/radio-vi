"""Read public song search metadata from YouTube Music when available."""

from functools import partial
import re


VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
SEARCH_LIMIT = 8


def _entry(result):
    identifier = result.get("videoId")
    title = result.get("title")
    if not isinstance(identifier, str) or not VIDEO_ID.fullmatch(identifier) or not isinstance(title, str) or not title.strip():
        return None
    artists = result.get("artists")
    if not isinstance(artists, list):
        return None
    names = [entry["name"] for entry in artists if isinstance(entry, dict) and isinstance(entry.get("name"), str)]
    if not names:
        return None
    candidate = {"id": identifier, "title": title, "artist": ", ".join(names),
                 "duration": result.get("duration_seconds")}
    if result.get("resultType") == "song":
        candidate["catalogSong"] = True
    if isinstance(result.get("isExplicit"), bool):
        candidate["explicit"] = result["isExplicit"]
    return candidate


def search_youtube_music(query):
    """Return public song metadata, or no candidates if the optional provider fails."""
    if not isinstance(query, str) or not query.strip():
        return []
    try:
        from requests import Session
        from requests.exceptions import RequestException
        from ytmusicapi import YTMusic
        from ytmusicapi.exceptions import YTMusicError
    except ImportError:
        return []

    try:
        with Session() as session:
            session.request = partial(session.request, timeout=(5, 10))
            client = YTMusic(requests_session=session)
            results = client.search(query, filter="songs", limit=SEARCH_LIMIT, ignore_spelling=True)
    except (RequestException, YTMusicError, KeyError, TypeError, ValueError, OSError):
        return []
    if not isinstance(results, list):
        return []
    return [entry for result in results[:SEARCH_LIMIT] if isinstance(result, dict) and (entry := _entry(result))]
