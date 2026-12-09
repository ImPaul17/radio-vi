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
    r"(?: \d+k| hd| hq)?|official|hd|hq|4k|original version"
)
CREDITS = re.compile(r"^(?:feat|featuring|ft)\s+")
BARE_CREDITS = re.compile(r"\s+(?:feat\.?|featuring|ft\.)\s+.+$", re.I)
CHANNEL_TAG = re.compile(r"\s*(?:\s+vevo|vevo|\s+(?:official(?: music)?|topic))$")
MASTER_LABEL = re.compile(r"(?:(?:\d{4} )?remaster(?:ed)?(?: \d{4})?)")
MASTER_YEAR = re.compile(r"\b\d{4}\b")
CONTENT_LABEL = re.compile(r"(?:clean|censored|explicit|uncensored)(?: version)?")
LENGTH_LABEL = re.compile(r"(short|single|album|long|extended) (?:version|edit|mix)")
BARE_LENGTH_LABEL = re.compile(rf"\b{LENGTH_LABEL.pattern}$")
SOUNDTRACK_LABEL = re.compile(r"from .+ soundtrack|(?:love )?theme from .+")
ARTIST_ALIASES = {"big punisher": "big pun", "wu tang": "wu tang clan"}
VERSION_TERMS = {
    "clean": r"\b(?:clean|censored)\b",
    "explicit": r"\b(?:explicit|uncensored|dirty version)\b",
    "edit": r"\b(?:radio edit|edited version)\b",
    "live": r"\b(?:live|en vivo|en directo)\b",
    "cover": r"\b(?:cover|tribute|karaoke|instrumental)\b",
    "alternate": r"\b(?:remix|rework|acoustic|demo|sped up|slowed(?: down)?|nightcore|bass boosted)\b",
}
VERSIONS = {name: re.compile(pattern) for name, pattern in VERSION_TERMS.items()}


def _key(value):
    if not isinstance(value, str):
        return ""
    text = "".join(char for char in normalize("NFKD", value.casefold()) if category(char) != "Mn")
    return " ".join(re.findall(r"[^\W_]+", text))


def _title_text(value):
    while isinstance(value, str) and (suffix := PRESENTATION_SUFFIX.search(value)):
        label = _key(next(group for group in suffix.groups() if group is not None))
        if not (PRESENTATION.fullmatch(label) or CREDITS.match(label) or MASTER_LABEL.fullmatch(label)
                or CONTENT_LABEL.fullmatch(label) or LENGTH_LABEL.fullmatch(label) or SOUNDTRACK_LABEL.fullmatch(label)):
            break
        value = value[:suffix.start()]
    return BARE_CREDITS.sub("", value).strip() if isinstance(value, str) else ""


def _title(value):
    return _key(_title_text(value))


def _trailing_labels(value):
    while isinstance(value, str) and (suffix := PRESENTATION_SUFFIX.search(value)):
        yield _key(next(group for group in suffix.groups() if group is not None))
        value = value[:suffix.start()]


def _master(value):
    for label in _trailing_labels(value):
        if MASTER_LABEL.fullmatch(label):
            year = MASTER_YEAR.search(label)
            return year[0] if year else "remaster"
    return None


def _length_version(value):
    for label in _trailing_labels(value):
        if match := LENGTH_LABEL.fullmatch(label):
            return match[1]
    match = BARE_LENGTH_LABEL.search(_key(value))
    return match[1] if match else None


def _soundtrack_credit(value):
    return any(SOUNDTRACK_LABEL.fullmatch(label) for label in _trailing_labels(value))


def _versions(value):
    if not isinstance(value, str):
        return set()
    annotations = re.findall(r"\(([^()]*)\)|\[([^\[\]]*)\]", value)
    annotations.extend((part,) for part in re.split(r"\s[-–—|]\s", value)[1:])
    flags = set()
    for fields in annotations:
        label = _key(next((field for field in fields if field), ""))
        if not SOUNDTRACK_LABEL.fullmatch(label):
            flags.update(name for name, pattern in VERSIONS.items() if pattern.search(label))
    suffix = _key(value)
    for name in ("clean", "explicit"):
        if re.search(rf"(?:{VERSIONS[name].pattern}) version$", suffix):
            flags.add(name)
    if re.search(r"\blive (?:at|from|in)\b", suffix):
        flags.add("live")
    for name in ("edit", "cover", "alternate"):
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
    tolerance = 3 if _soundtrack_credit(track.get("title")) or _length_version(track.get("title")) else _duration_tolerance(expected)
    return bool(actual and (not expected or abs(expected - actual) <= tolerance))


def _artists(value):
    if not isinstance(value, str) or not value:
        return (), ""
    return tuple(filter(None, map(_key, ARTIST_SEPARATOR.split(value)))), _key(value)


def _artist_key(name):
    name = name.removeprefix("the ")
    return ARTIST_ALIASES.get(name, name).replace(" ", "")


def _credit_keys(value):
    parts, whole = _artists(value)
    return {_artist_key(name) for name in (whole, *parts) if name}


def spotify_search_queries(track):
    """Try the complete credit first, then simpler forms that retain title and artist."""
    artist = track["artist"]
    primary = ARTIST_SEPARATOR.split(artist, maxsplit=1)[0].strip()
    title = track["title"]
    core = _title_text(title)
    queries = [f"{title} {artist}", f"{title} {primary}", f"{core} {primary}"]
    if track.get("explicit") is False:
        queries.append(f"{core} {primary} clean")
    return tuple(dict.fromkeys(" ".join(query.split()) for query in queries))


def matching_video_ids(track, entries):
    expected_title = _title(track.get("title"))
    artists, artist = _artists(track.get("artist"))
    expected_time = _duration(track.get("durationMs")) / 1000
    expected_versions = _versions(track.get("title"))
    expected_master = _master(track.get("title"))
    expected_length = _length_version(track.get("title"))
    expected_soundtrack = _soundtrack_credit(track.get("title"))
    if not expected_title or not artists:
        return []

    artist_keys = {_artist_key(artist), _artist_key(artists[0])}
    ranked = {}
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        video_id, raw_title = entry.get("id"), entry.get("title")
        if not isinstance(video_id, str) or not VIDEO_ID.fullmatch(video_id) or not isinstance(raw_title, str):
            continue
        parts = re.split(r"\s[-–—|]\s", raw_title, maxsplit=1)
        prefix = len(parts) == 2 and _title(parts[1]) == expected_title and bool(_credit_keys(parts[0]) & artist_keys)
        titled = parts[1] if prefix else raw_title
        variants = _versions(titled) | _versions(entry.get("track"))
        if (variants - {"clean", "explicit"}) != (expected_versions - {"clean", "explicit"}):
            continue
        if (track.get("explicit") is True or "explicit" in expected_versions) and "clean" in variants:
            continue
        if (track.get("explicit") is False or "clean" in expected_versions) and "explicit" in variants:
            continue
        if "clean" in expected_versions and "clean" not in variants and entry.get("explicit") is not False:
            continue
        if isinstance(track.get("explicit"), bool) and isinstance(entry.get("explicit"), bool) and track["explicit"] != entry["explicit"]:
            continue

        if expected_title not in {_title(titled), _title(raw_title), _title(entry.get("track"))}:
            continue
        artist_credit = bool(_credit_keys(entry.get("artist")) & artist_keys)
        channel = _key(entry.get("channel") or entry.get("uploader"))
        artist_channel = CHANNEL_TAG.sub("", channel).strip()
        channel_matches = _artist_key(artist_channel) in artist_keys
        if not (channel_matches or artist_credit or prefix):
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

        length = _length_version(titled) or _length_version(entry.get("track"))
        has_soundtrack = _soundtrack_credit(titled) or _soundtrack_credit(entry.get("track"))
        if (expected_soundtrack or has_soundtrack or expected_length or length) and (
            not expected_time or not actual_time or difference > 3
        ):
            continue
        safe_catalog_match = bool(artist_credit and entry.get("catalogSong") and difference <= 2)
        if expected_length != length and not (expected_length and not length and safe_catalog_match):
            continue

        master = _master(titled) or _master(entry.get("track"))
        same_master = master == expected_master
        undated_master = "remaster" in {expected_master, master} and expected_master is not None and master is not None
        unmarked_master = (expected_master and not master and entry.get("explicit") is track.get("explicit")
                           and isinstance(track.get("explicit"), bool))
        if not same_master and not (safe_catalog_match and (undated_master or unmarked_master)):
            continue

        explicit = track.get("explicit")
        content_verified = isinstance(explicit, bool) and (entry.get("explicit") is explicit
                                                           or ("explicit" if explicit else "clean") in variants)
        priority = (same_master, expected_length == length, bool(expected_time and actual_time),
                    content_verified, official, channel_matches, -difference)
        if video_id not in ranked or priority > ranked[video_id]:
            ranked[video_id] = priority
    return sorted(ranked, key=ranked.get, reverse=True)
