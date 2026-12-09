"""Rank search results that plausibly contain the same recording as a track."""

import math
import re
from unicodedata import category, normalize


VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
ARTIST_SEPARATOR = re.compile(r"\s*(?:[,•;&]|\s+(?:and|feat\.?|ft\.?)\s+)\s*", re.I)
PRESENTATION_SUFFIX = re.compile(
    r"(?:\(([^()]*)\)|\[([^\[\]]*)\]|\s[-–—|]\s([^–—|()\[\]]+))\s*$"
)
PRESENTATION = re.compile(
    r"(?:official )?(?:(?:music |lyrics? )?video|audio|visualizer|lyrics?|letra|lyric video)"
    r"(?: \d+k| hd| hq)?|official|hd|hq|4k"
)
CREDITS = re.compile(r"^(?:feat|featuring|ft)\s+")
CHANNEL_TAG = re.compile(r"\s*(?:\s+vevo|vevo|\s+(?:official(?: music)?|topic))$")
VERSION_TERMS = {
    "clean": r"\b(?:clean|censored|radio edit|edited version)\b",
    "explicit": r"\b(?:explicit|uncensored|dirty version)\b",
    "live": r"\b(?:live|en vivo|en directo)\b",
    "cover": r"\b(?:cover|tribute|karaoke|instrumental)\b",
    "alternate": r"\b(?:remix|rework|remaster(?:ed)?|acoustic|demo|sped up|slowed(?: down)?|nightcore|bass boosted)\b",
}
VERSIONS = {name: re.compile(pattern) for name, pattern in VERSION_TERMS.items()}


def _key(value):
    if not isinstance(value, str):
        return ""
    text = "".join(char for char in normalize("NFKD", value.casefold()) if category(char) != "Mn")
    return " ".join(re.findall(r"[^\W_]+", text))


def _title(value):
    while isinstance(value, str) and (suffix := PRESENTATION_SUFFIX.search(value)):
        label = _key(next(group for group in suffix.groups() if group is not None))
        if not (PRESENTATION.fullmatch(label) or CREDITS.match(label)):
            break
        value = value[:suffix.start()]
    return _key(value)


def _versions(value):
    if not isinstance(value, str):
        return set()
    annotations = re.findall(r"\(([^()]*)\)|\[([^\[\]]*)\]", value)
    annotations.extend((part,) for part in re.split(r"\s[-–—|]\s", value)[1:])
    flags = set()
    for fields in annotations:
        label = _key(next((field for field in fields if field), ""))
        flags.update(name for name, pattern in VERSIONS.items() if pattern.search(label))
    suffix = _key(value)
    for name in ("clean", "explicit", "cover", "alternate"):
        tail = rf"(?:{VERSIONS[name].pattern})(?: version| edit| \d{{4}})?$"
        if re.search(tail, suffix):
            flags.add(name)
    return flags


def _duration(value):
    try:
        seconds = float(value)
    except (ValueError, TypeError):
        return 0
    return seconds if math.isfinite(seconds) and seconds > 0 else 0


def _duration_tolerance(seconds):
    return min(9, max(4, seconds * .03))


def duration_matches(track, duration_ms):
    """Check downloaded duration when Spotify provided a reference duration."""
    expected = _duration(track.get("durationMs")) / 1000
    actual = _duration(duration_ms) / 1000
    return bool(actual and (not expected or abs(expected - actual) <= _duration_tolerance(expected)))


def _artists(value):
    if not isinstance(value, str) or not value:
        return (), ""
    return tuple(filter(None, map(_key, ARTIST_SEPARATOR.split(value)))), _key(value)


def _has_artist(credit, artist):
    return bool(artist and f" {artist} " in f" {credit} ")


def matching_video_ids(track, entries):
    expected_title = _title(track.get("title"))
    artists, artist = _artists(track.get("artist"))
    expected_time = _duration(track.get("durationMs")) / 1000
    expected_versions = _versions(track.get("title"))
    if not expected_title or not artists:
        return []

    ranked = {}
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        video_id, raw_title = entry.get("id"), entry.get("title")
        if not isinstance(video_id, str) or not VIDEO_ID.fullmatch(video_id) or not isinstance(raw_title, str):
            continue
        parts = re.split(r"\s[-–—|]\s", raw_title, maxsplit=1)
        candidate_credit = _key(parts[0])
        prefix = (candidate_credit if len(parts) == 2 and _title(parts[1]) == expected_title
                  and _has_artist(candidate_credit, artists[0]) else "")
        titled = parts[1] if prefix else raw_title
        variants = _versions(titled) | _versions(entry.get("track"))
        if (variants - {"clean", "explicit"}) != (expected_versions - {"clean", "explicit"}):
            continue
        if (track.get("explicit") is True or "explicit" in expected_versions) and "clean" in variants:
            continue
        if (track.get("explicit") is False or "clean" in expected_versions) and "explicit" in variants:
            continue
        if isinstance(track.get("explicit"), bool) and isinstance(entry.get("explicit"), bool) and track["explicit"] != entry["explicit"]:
            continue

        if expected_title not in {_title(titled), _title(raw_title), _title(entry.get("track"))}:
            continue
        channel = _key(entry.get("channel") or entry.get("uploader"))
        artist_channel = CHANNEL_TAG.sub("", channel).strip()
        credited = _key(entry.get("artist"))
        channel_matches = artist_channel in {artist, artists[0]} or (
            channel.endswith("vevo") and artist_channel.replace(" ", "") in {artist.replace(" ", ""), artists[0].replace(" ", "")}
        )
        if not (channel_matches or _has_artist(credited, artists[0]) or _has_artist(prefix, artists[0])):
            continue

        official = channel_matches and channel != artist_channel
        actual_time = _duration(entry.get("duration"))
        if expected_time and actual_time:
            difference = abs(expected_time - actual_time)
            if difference > _duration_tolerance(expected_time):
                continue
        elif official and _title(titled) == expected_title:
            difference = _duration_tolerance(expected_time) + 1
        else:
            continue

        priority = (bool(expected_time and actual_time), official, channel_matches, -difference)
        if video_id not in ranked or priority > ranked[video_id]:
            ranked[video_id] = priority
    return sorted(ranked, key=ranked.get, reverse=True)
