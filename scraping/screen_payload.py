"""
Parsing of the MAWAQIT mosque screen page.

History
-------
Up to early December 2026 the mosque page (``https://mawaqit.net/{lang}/{slug}``)
embedded the mosque configuration in the HTML as plain JSON::

    <script> var confData = {...}; </script>

MAWAQIT has since replaced this with an *encrypted* payload:

    <script type="application/octet-stream" id="screen-payload">BASE64</script>

which the browser decodes at runtime.  The decoding routine lives in the
webpack bundle (chunk ``3109`` at the time of writing,
``/build/3109.2d6e10ef.js``) and is::

    var key = "k3Yq9vT2mW8xR4pL7nB1cZ6hJ0sD5fGa";
    var el = document.getElementById("screen-payload");
    window.confData = function (t) {
        for (var e = atob(t), n = "", s = 16; s < e.length; s++) {
            var o = s - 16;
            n += String.fromCharCode(
                e.charCodeAt(s) ^ e.charCodeAt(o % 16) ^ key.charCodeAt(o % 32)
            );
        }
        return JSON.parse(n);
    }(el.textContent.trim());

i.e. base64-decode the payload, drop the first 16 bytes (a per-message salt)
and XOR every following byte with the salt byte ``salt[(i - 16) % 16]`` and the
key byte ``key[(i - 16) % 32]``.  The result is the JSON configuration.

This module is a faithful Python port of that routine, plus helpers to read the
other pieces of information the page exposes next to it (mosque coordinates,
internal id, locale, og: title, mosque UUID) so that the API can keep serving
the same information as before the redesign.

The 32-character key is embedded in a JS bundle that MAWAQIT may rebuild at any
time.  ``decode_screen_payload`` therefore accepts the bundled default key and
falls back to a key extracted from the bundles referenced by the page itself
(see ``extract_key_from_bundle``), so a key rotation does not immediately break
the scraper.
"""

import base64
import json
import logging
import re
from typing import Dict, List, Optional

logger = logging.getLogger("mawaqit.scraping")

# 32-character key embedded in the MAWAQIT frontend bundle that decodes
# screen-payload (bundle /build/3109.2d6e10ef.js, observed 2026-12-16).
DEFAULT_PAYLOAD_KEY = "k3Yq9vT2mW8xR4pL7nB1cZ6hJ0sD5fGa"

# Number of leading bytes of the decoded blob used as the XOR salt.
SALT_LENGTH = 16

_SCREEN_PAYLOAD_RE = re.compile(
    r'<script[^>]*type="application/octet-stream"[^>]*id="screen-payload"[^>]*>'
    r"(.*?)</script>",
    re.DOTALL | re.IGNORECASE,
)
_SCREEN_PAYLOAD_RE_ALT = re.compile(
    r'<script[^>]*id="screen-payload"[^>]*type="application/octet-stream"[^>]*>'
    r"(.*?)</script>",
    re.DOTALL | re.IGNORECASE,
)

# "let mosqueId = 47153" / "let longitude = 35.3400398;" / "let lang = 'fr';"
_INLINE_VAR_RE = re.compile(
    r"""\blet\s+(?P<name>[A-Za-z_]\w*)\s*=\s*(?P<value>[^;\n]+?)\s*;?\s*(?:\n|</script>)""",
)

# /api/2.0/mosque/<uuid>/weather?unit=C
_MOSQUE_UUID_RE = re.compile(
    r"/api/2\.0/mosque/([0-9a-fA-F-]{36})/", re.IGNORECASE
)

# <meta property="og:title" content="مسجد عثمان بن عفان"/>
_OG_TITLE_RE = re.compile(
    r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']*)["\']',
    re.IGNORECASE,
)
_OG_TITLE_RE_ALT = re.compile(
    r'<meta[^>]+content=["\']([^"\']*)["\'][^>]+property=["\']og:title["\']',
    re.IGNORECASE,
)

# <script src="/build/runtime.6056f1c3.js" ...>
_BUNDLE_SRC_RE = re.compile(r'<script[^>]+src="(/build/[^"]+\.js)"')

# 32-char key next to the screen-payload decoder inside a bundle.
_BUNDLE_KEY_RE = re.compile(r'"([A-Za-z0-9]{32})"')

# Fast path to the decoder inside a bundle: the element lookup precedes it.
_SCREEN_PAYLOAD_BUNDLE_ANCHOR = 'getElementById("screen-payload")'


class ScreenPayloadNotFound(Exception):
    """The page does not contain the encrypted screen-payload element."""


class ScreenPayloadDecodeError(Exception):
    """The screen-payload element exists but could not be decoded."""


# Legacy (pre-December 2026) inline configuration:
# <script> var confData = {...}; </script>
_LEGACY_CONFDATA_RE = re.compile(r"(?:var|let)\s+confData\s*=\s*", re.DOTALL)


def find_screen_payload(html: str) -> str:
    """Return the raw (base64) text of the screen-payload element.

    Raises ScreenPayloadNotFound when the element is absent — which since the
    December 2026 redesign is also the signature of "the page layout changed
    again".
    """
    match = _SCREEN_PAYLOAD_RE.search(html) or _SCREEN_PAYLOAD_RE_ALT.search(html)
    if not match:
        raise ScreenPayloadNotFound("no <script id=screen-payload> element in page")
    return match.group(1).strip()


def decode_screen_payload(text: str, key: str = DEFAULT_PAYLOAD_KEY) -> dict:
    """Decode a screen-payload into the mosque configuration dict.

    Faithful port of the MAWAQIT frontend decoder (see module docstring).
    Raises ScreenPayloadDecodeError if the blob cannot be decoded, so callers
    can distinguish "no payload" from "unreadable payload".
    """
    try:
        blob = base64.b64decode(text, validate=False)
    except Exception as exc:  # binascii.Error, ValueError
        raise ScreenPayloadDecodeError(f"payload is not valid base64: {exc}") from exc

    if len(blob) <= SALT_LENGTH:
        raise ScreenPayloadDecodeError(
            f"payload too short ({len(blob)} bytes, expected > {SALT_LENGTH})"
        )

    key_bytes = key.encode("utf-8")
    out = bytearray()
    for index in range(SALT_LENGTH, len(blob)):
        offset = index - SALT_LENGTH
        out.append(blob[index] ^ blob[offset % SALT_LENGTH] ^ key_bytes[offset % len(key_bytes)])

    try:
        text_plain = out.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ScreenPayloadDecodeError(f"decoded payload is not UTF-8: {exc}") from exc

    try:
        conf = json.loads(text_plain)
    except json.JSONDecodeError as exc:
        raise ScreenPayloadDecodeError(f"decoded payload is not JSON: {exc}") from exc

    if not isinstance(conf, dict):
        raise ScreenPayloadDecodeError(
            f"decoded payload is {type(conf).__name__}, expected object"
        )
    return conf


def _extract_json_object(text: str, start: int) -> Optional[str]:
    """Return the balanced {...} JSON object starting at ``start``.

    Handles nested objects and JSON string escaping, unlike a naive
    non-greedy regex which stops at the first closing brace.
    """
    depth = 0
    in_string = False
    escaped = False
    for index in range(start, len(text)):
        char = text[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
        elif char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return text[start:index + 1]
    return None


def find_legacy_conf_data(html: str) -> Optional[dict]:
    """Parse the legacy plain ``var confData = {...};`` element, if any.

    MAWAQIT replaced it with the encrypted screen-payload in December 2026, but
    the format is kept as a fallback (e.g. if MAWAQIT reverts the change) — the
    old scraper broke precisely because it only knew this one format.
    """
    match = _LEGACY_CONFDATA_RE.search(html)
    if not match:
        return None
    start = html.find("{", match.end())
    if start == -1:
        return None
    raw = _extract_json_object(html, start)
    if raw is None:
        return None
    try:
        conf = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return conf if isinstance(conf, dict) else None


def extract_key_from_bundle(bundle_text: str) -> Optional[str]:
    """Extract the screen-payload key from a frontend JS bundle.

    Looks for the ``getElementById("screen-payload")`` anchor and returns the
    nearest 32-character alphanumeric string before it (the ``var key = "...";``
    declaration in the minified code).  Returns None when not found.
    """
    anchor = bundle_text.find(_SCREEN_PAYLOAD_BUNDLE_ANCHOR)
    if anchor == -1:
        return None
    window = bundle_text[max(0, anchor - 600):anchor]
    matches = _BUNDLE_KEY_RE.findall(window)
    return matches[-1] if matches else None


def extract_bundle_urls(html: str) -> List[str]:
    """Return the /build/*.js bundle URLs referenced by the page."""
    seen: List[str] = []
    for url in _BUNDLE_SRC_RE.findall(html):
        if url not in seen:
            seen.append(url)
    return seen


def extract_inline_vars(html: str) -> Dict[str, str]:
    """Parse the ``let x = y`` variables of the inline bootstrap script.

    The page exposes ``mosqueId``, ``latitude``, ``longitude``, ``locale``,
    ``lang``, ``lastUpdated`` … in a small inline <script> next to the payload.
    """
    vars: Dict[str, str] = {}
    for match in _INLINE_VAR_RE.finditer(html):
        name = match.group("name")
        value = match.group("value").strip()
        if len(value) >= 2 and value[0] == "'" and value[-1] == "'":
            value = value[1:-1]
        if name not in vars:
            vars[name] = value
    return vars


def extract_mosque_uuid(html: str) -> Optional[str]:
    """Return the mosque UUID used by the /api/2.0/ endpoints, when present."""
    match = _MOSQUE_UUID_RE.search(html)
    return match.group(1).lower() if match else None


def extract_mosque_name(html: str) -> Optional[str]:
    """Return the mosque display name from the og:title meta tag."""
    match = _OG_TITLE_RE.search(html) or _OG_TITLE_RE_ALT.search(html)
    return match.group(1).strip() if match else None
