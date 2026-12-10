"""Map-share links a Gathering destination may carry (ROO-236).

Only official Google Maps and Apple Maps HTTPS share links are accepted, matched by exact host and path
family. The link is checked by shape only and kept as the organizer pasted it: the server never fetches,
expands, follows redirects of, or reads coordinates from it.
"""

from typing import Callable
from urllib.parse import urlsplit

from portal.domain.fellowship.constants import GATHERING_MAP_URL_MAX_LENGTH


def _non_empty_path(path: str, query: str) -> bool:
    return len(path) > 1


def _prefixed(prefix: str) -> Callable[[str, str], bool]:
    return lambda path, query: path.startswith(prefix) and len(path) > len(prefix)


def _google_maps_path(path: str, query: str) -> bool:
    return path == "/maps" or path.startswith("/maps/")


def _legacy_google_maps(path: str, query: str) -> bool:
    # maps.google.com also serves /url, a redirector to any website, so only map paths and a queried root count.
    return _google_maps_path(path, query) or (path in ("", "/") and bool(query))


def _apple_maps(path: str, query: str) -> bool:
    return len(path) > 1 or bool(query)


# Exact hostnames (no subdomain or suffix matching) and the (path, query) each one shares a place under.
_SUPPORTED_HOSTS: dict[str, Callable[[str, str], bool]] = {
    "maps.app.goo.gl": _non_empty_path,
    "goo.gl": _prefixed("/maps/"),
    "google.com": _google_maps_path,
    "www.google.com": _google_maps_path,
    "maps.google.com": _legacy_google_maps,
    "maps.apple.com": _apple_maps,
    "maps.apple": _prefixed("/p/"),
}


def _has_dot_segment(path: str) -> bool:
    return any(segment.lower().replace("%2e", ".") in (".", "..") for segment in path.split("/"))


def is_supported_map_url(url: str) -> bool:
    """Whether `url` is an official Google Maps or Apple Maps share link this API accepts."""
    if not url or len(url) > GATHERING_MAP_URL_MAX_LENGTH:
        return False
    if any(character.isspace() or not character.isprintable() or character == "\\" for character in url):
        return False
    parts = urlsplit(url)
    if parts.scheme != "https" or "@" in parts.netloc:
        return False
    try:
        if parts.port is not None:
            return False
    except ValueError:
        return False
    if _has_dot_segment(parts.path):
        return False
    path_matches = _SUPPORTED_HOSTS.get(parts.hostname or "")
    return path_matches is not None and path_matches(parts.path, parts.query)
