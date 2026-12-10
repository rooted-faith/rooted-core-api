"""Official Google Maps and Apple Maps share links a map-link destination may carry (ROO-236)."""

import pytest

from portal.domain.fellowship.constants import GATHERING_MAP_URL_MAX_LENGTH
from portal.domain.fellowship.map_links import is_supported_map_url


@pytest.mark.parametrize(
    "url",
    [
        "https://maps.app.goo.gl/AbCdEf123",
        "https://goo.gl/maps/AbCdEf123",
        "https://www.google.com/maps/place/Taipei+101/@25.0339639,121.5644722,17z",
        "https://google.com/maps?q=1+Main+St",
        "https://www.google.com/maps",
        "https://maps.google.com/?q=1+Main+St",
        "https://maps.google.com/maps?cid=123",
        "https://maps.apple.com/place?place-id=I7C250D2CDCB364A&name=Grace%20Church",
        "https://maps.apple.com/?address=1%20Main%20St&ll=25.03,121.56&q=Grace",
        "https://maps.apple.com/?q=Grace",
        "https://maps.apple.com/directions?destination=Grace",
        "https://maps.apple/p/AbCdEf.123",
        "https://MAPS.APPLE.COM/place?name=Grace",
        "https://www.google.com/maps/place/台北101",
        "https://maps.app.goo.gl/AbCdEf123#fragment",
        "https://maps.google.com/?q=1.2+Main+St..",
        "https://maps.apple.com/?q=..&ll=25.03,121.56",
        "https://maps.google.com/maps?q=.",
    ],
)
def test_official_share_links_are_supported(url) -> None:
    assert is_supported_map_url(url)


@pytest.mark.parametrize(
    "url",
    [
        # Not HTTPS.
        "http://maps.apple.com/place?name=Grace",
        "maps.apple.com/place?name=Grace",
        "//maps.app.goo.gl/AbCdEf123",
        "javascript:alert(1)",
        "geo:25.03,121.56",
        # Arbitrary or look-alike hosts.
        "https://example.com/maps/place/Grace",
        "https://maps.apple.com.evil.example/place",
        "https://evilmaps.apple.com/place",
        "https://maps.apple.com./place",
        "https://maps.app.goo.gl.evil.example/AbCdEf123",
        "https://evil-google.com/maps",
        "https://www.google.com.evil.example/maps",
        "https://maps.google.co/maps",
        "https://www.google.com.tw/maps/place/Taipei",
        "https://apple.com/maps",
        # Credentials, ports, and parser confusion.
        "https://user:pass@maps.apple.com/place",
        "https://maps.apple.com@evil.example/place",
        "https://evil.example\\@maps.apple.com/place",
        "https://maps.apple.com\\evil.example/place",
        "https://maps.apple.com:8443/place",
        "https://maps.apple.com:443/place",
        "https://maps.apple.com:notaport/place",
        # Right host, wrong path family.
        "https://www.google.com/search?q=maps",
        "https://www.google.com/mapsevil",
        "https://www.google.com/",
        "https://goo.gl/AbCdEf123",
        "https://goo.gl/maps/",
        "https://maps.google.com/url?q=https://evil.example",
        "https://maps.google.com/",
        "https://maps.google.com",
        "https://maps.apple.com/",
        "https://maps.apple.com",
        "https://maps.app.goo.gl/",
        "https://maps.app.goo.gl",
        "https://maps.apple/",
        "https://maps.apple/other/AbCdEf",
        # Dot segments (including percent-encoded dots) on any supported host.
        "https://www.google.com/maps/../url?q=https://evil.example",
        "https://google.com/maps/../url?q=https://evil.example",
        "https://maps.google.com/maps/../url?q=https://evil.example",
        "https://maps.google.com/maps/%2e%2E/url?q=https://evil.example",
        "https://maps.apple/p/..",
        "https://goo.gl/maps/../AbC",
        "https://maps.app.goo.gl/..",
        "https://maps.app.goo.gl/.",
        "https://maps.apple.com/place/../other",
        "https://maps.apple.com/.",
        "https://www.google.com/maps/.",
        "https://www.google.com/maps/./place/Taipei",
        "https://maps.google.com/maps/%2e/place/Taipei",
        "https://maps.google.com/maps/%2E/place/Taipei",
        "https://maps.apple/p/.%2e",
        "https://maps.apple/p/%2E.",
        # Whitespace and control characters inside the link.
        "https://maps.apple.com/place?name=Grace Church",
        "https://maps.apple.com/place?name=Grace\nChurch",
        "https://maps.apple.com/place?name=Grace\x00",
        "",
        "https://",
    ],
)
def test_everything_else_is_refused(url) -> None:
    assert not is_supported_map_url(url)


def test_links_longer_than_the_limit_are_refused() -> None:
    prefix = "https://maps.apple.com/place?name="

    assert is_supported_map_url(prefix + "a" * (GATHERING_MAP_URL_MAX_LENGTH - len(prefix)))
    assert not is_supported_map_url(prefix + "a" * (GATHERING_MAP_URL_MAX_LENGTH - len(prefix) + 1))
