"""services/browser/ratelimit.py — per-site politeness for the headless browser.

Every vendor fetch runs through :mod:`services.browser.session`, and every one
of those calls funnels through the helpers here so a single human-guided search
can only ever make the requests that search actually needs — never a runaway
loop hammering a vendor. This is politeness, not stealth: the goal is to behave
like one considerate visitor (one request at a time, spaced out, backing off
when a site signals "slow down"), which is exactly what keeps a user's own IP
and account in good standing.

Four layers. The first three are persisted in the site's profile-metadata sidecar
(:mod:`services.browser.profiles`) so they survive process restarts; the fourth
is in-process:

1. **Minimum inter-request delay** — at least ``min_interval`` seconds between
   two fetches of the same site (default 3s).
2. **Published crawl-delay** — user-initiated interactive fetches honour the
   origin's ``robots.txt`` ``Crawl-delay`` when longer than our default.
   Origins are cached independently and consulted lazily after the first
   request. This is a pacing policy, not a crawler access-policy check:
   ``Disallow`` is intentionally not enforced for these interactive requests.
3. **Exponential backoff on 429/403/503** — when a site returns a rate-limit,
   bot-wall, or unavailable status, its cooldown grows exponentially
   (``base * 2**(n-1)``, capped), honours longer ``Retry-After`` values, and
   resets on the next clean fetch. Prevents a polite retry from
   turning into a hammer against a site that is already pushing back.
4. **Rolling request ceilings** — a per-site and a whole-process hard cap on
   requests in any one hour, a backstop so an accidental loop (e.g. a bug calling
   part_search hundreds of times) trips a ceiling and degrades cleanly instead
   of flooding a vendor. Sized as a runaway-guard, not a normal-use limit.

Concurrency is capped at 1 per site elsewhere — :func:`profiles.profile_lock`
serialises every persistent-context open for a site — so this module does not
re-implement it.

All knobs read conservative defaults that can be raised or lowered via env vars
(``CHUDWARE_BROWSER_*``); nothing here ever raises — ceiling/cooldown states are
reported back as data for the caller to degrade on.

A caller under a wall-clock deadline must never be *put to sleep* past it:
:func:`seconds_until_ready` answers "how long would this wait be" without
waiting, and :func:`wait`'s ``max_wait_s`` bounds the block and hands the
unslept remainder back as data. That is the only way an agent tool can turn "the
site is cooling down" into an answer instead of a timeout — see
:func:`services.browser.session.browser_download`.
"""
from __future__ import annotations

import os
import threading
import time
from collections import Counter, deque
from urllib.parse import urlsplit

from . import profiles


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ[name])
    except (KeyError, ValueError):
        return default


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ[name])
    except (KeyError, ValueError):
        return default


#: Default minimum seconds between two fetches of the same site.
DEFAULT_MIN_INTERVAL_S = _env_float("CHUDWARE_BROWSER_MIN_INTERVAL_S", 3.0)
#: Exponential-backoff base (first 429/403 cooldown) and ceiling.
BACKOFF_BASE_S = _env_float("CHUDWARE_BROWSER_BACKOFF_BASE_S", 30.0)
BACKOFF_MAX_S = _env_float("CHUDWARE_BROWSER_BACKOFF_MAX_S", 900.0)
#: Runaway-guard ceilings: max fetches per site and per whole process, in any
#: rolling ``REQUEST_WINDOW_S``.
MAX_REQ_PER_SITE = _env_int("CHUDWARE_BROWSER_MAX_REQ_PER_SITE", 120)
MAX_REQ_PER_PROCESS = _env_int("CHUDWARE_BROWSER_MAX_REQ_PER_PROCESS", 600)
#: Window for the ceilings above. The worker lives for days, so a per-run count
#: would eventually refuse every fetch until restart.
REQUEST_WINDOW_S = 3600.0
#: How long a fetched robots.txt crawl-delay is cached before we re-read it.
_ROBOTS_TTL_S = 24 * 3600.0
#: Budget for the best-effort robots.txt read. It is a politeness hint, not
#: content, so it must never become a long stall on the fetch critical path.
_ROBOTS_TIMEOUT_S = _env_float("CHUDWARE_BROWSER_ROBOTS_TIMEOUT_S", 5.0)
#: HTTP statuses that mean "the site is asking us to slow down / backing us off".
_BACKOFF_STATUSES = frozenset({403, 429, 503})


# ---------------------------------------------------------------------------
# 4. Rolling request ceilings (in-process, also cleared on restart or explicitly).
# ---------------------------------------------------------------------------

_counts_lock = threading.Lock()
#: ``(monotonic time, site key)`` per allowed request, oldest first. Refused
#: requests are not recorded, so it never exceeds ``MAX_REQ_PER_PROCESS``.
_requests: deque[tuple[float, str]] = deque()


def reset_session_counts() -> None:
    """Zero the request ceilings (test hook / new-run reset)."""
    with _counts_lock:
        _requests.clear()


def _expire_requests_locked(now: float) -> None:
    while _requests and now - _requests[0][0] >= REQUEST_WINDOW_S:
        _requests.popleft()


def reserve_request(site: str) -> str | None:
    """Count one request against ``site``'s and the process's rolling ceiling.

    Returns ``None`` when the request is allowed, or a short reason string when a
    ceiling is already reached (the caller should degrade, not fetch). Counting
    happens here (before the fetch) so a tight loop trips the guard immediately.
    """
    key = profiles.slug(site)
    with _counts_lock:
        now = time.monotonic()
        _expire_requests_locked(now)
        if len(_requests) >= MAX_REQ_PER_PROCESS:
            return "request_ceiling_process"
        if sum(k == key for _, k in _requests) >= MAX_REQ_PER_SITE:
            return "request_ceiling_site"
        _requests.append((now, key))
        return None


def session_counts() -> dict[str, object]:
    """Snapshot of the requests counted in the current window (for status/tests)."""
    with _counts_lock:
        _expire_requests_locked(time.monotonic())
        return {"process": len(_requests),
                "per_site": dict(Counter(key for _, key in _requests)),
                "max_per_site": MAX_REQ_PER_SITE, "max_per_process": MAX_REQ_PER_PROCESS}


# ---------------------------------------------------------------------------
# 2. Published crawl-delay from robots.txt (delay only — never Disallow).
# ---------------------------------------------------------------------------

def _fetch_robots_crawl_delay(origin: str) -> float | None:
    """Read an origin's robots.txt and return the ``*`` group's crawl-delay.

    A bare host is interpreted as HTTPS. Failures are best-effort and bounded.
    """
    try:
        from services.net.safe_http import get
        origin = origin if "://" in origin else f"https://{origin}"
        response = get(f"{origin}/robots.txt", schemes=("http", "https"),
                       headers={"User-Agent": "Mozilla/5.0 (Chudware parts browser)"},
                       max_bytes=65536, idle_timeout=_ROBOTS_TIMEOUT_S)
        response.raise_for_status()
        text = response.text
    except Exception:  # noqa: BLE001 — no robots / network error → no published delay
        return None
    # Parse the '*' user-agent group's Crawl-delay (simple, tolerant scan).
    applies = False
    delay: float | None = None
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        field, _, value = line.partition(":")
        field = field.strip().lower()
        value = value.strip()
        if field == "user-agent":
            applies = value == "*"
        elif field == "crawl-delay" and applies:
            try:
                delay = float(value)
            except ValueError:
                pass
    return delay


def crawl_delay(site: str, url: str | None) -> float | None:
    """Return the requested origin's cached crawl-delay, refreshing after the TTL."""
    if not url:
        return None
    try:
        parsed = urlsplit(url)
        host, port = parsed.hostname, parsed.port
    except ValueError:
        return None
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https") or not host:
        return None
    host = host.lower()
    if ":" in host:
        host = f"[{host}]"
    default_port = 443 if scheme == "https" else 80
    origin = f"{scheme}://{host}"
    if port is not None and port != default_port:
        origin += f":{port}"
    meta = profiles.load_meta(site)
    origins = meta.get("robots_origins")
    origins = dict(origins) if isinstance(origins, dict) else {}
    cached = origins.get(origin)
    if isinstance(cached, dict):
        fetched = cached.get("fetched_ts")
        if isinstance(fetched, (int, float)) and time.time() - fetched < _ROBOTS_TTL_S:
            delay = cached.get("crawl_delay")
            return float(delay) if isinstance(delay, (int, float)) else None
    delay = _fetch_robots_crawl_delay(origin)
    origins[origin] = {"fetched_ts": time.time(), "crawl_delay": delay}
    profiles.save_meta(site, robots_origins=origins)
    return delay


# ---------------------------------------------------------------------------
# 1 + 3. Inter-request delay and 429/403 backoff cooldown.
# ---------------------------------------------------------------------------

def seconds_until_ready(site: str, *, min_interval: float = DEFAULT_MIN_INTERVAL_S,
                        url: str | None = None) -> float:
    """Seconds ``site`` must still wait before the next fetch (0.0 if ready now).

    The wait is the max of (a) the inter-request delay since the last fetch —
    itself the larger of ``min_interval`` and any published crawl-delay — and
    (b) any active 429/403 backoff cooldown.

    The crawl-delay is read only inside branch (a), so it is only consulted when
    ``last_fetch_ts`` exists. Without one there is no inter-request window to
    stretch and the published delay provably cannot change the result — while
    fetching it is a blocking network round-trip on the fetch critical path
    (measured 2026-07-26 against six vendor hosts: 133-256ms typical, and a full
    ``_ROBOTS_TIMEOUT_S`` stall on us.misumi-ec.com, whose robots.txt never
    answers). A site's first fetch of a run used to pay that for nothing.
    """
    meta = profiles.load_meta(site)
    now = time.time()

    remaining = 0.0
    last = meta.get("last_fetch_ts")
    if isinstance(last, (int, float)):
        effective_interval = min_interval
        published = crawl_delay(site, url)
        if published and published > effective_interval:
            effective_interval = published
        remaining = max(remaining, effective_interval - (now - last))

    cooldown_until = meta.get("rl_cooldown_until")
    if isinstance(cooldown_until, (int, float)):
        remaining = max(remaining, cooldown_until - now)

    return remaining if remaining > 0 else 0.0


def wait(site: str, *, min_interval: float = DEFAULT_MIN_INTERVAL_S,
         url: str | None = None, max_wait_s: float | None = None,
         _sleep=time.sleep) -> float:
    """Block until ``site`` is ready to fetch again. Returns seconds waited.

    ``max_wait_s`` BOUNDS the block: when the remaining wait exceeds it, nothing
    is slept and the full remaining wait comes back as DATA, so a return value
    ``> max_wait_s`` means "refused, this much is still owed" and any other
    return value means "slept exactly that long". Callers under a wall-clock
    deadline need that, because :data:`BACKOFF_MAX_S` (900 s) is larger than the
    LONGEST harness tool timeout in the repo (600 s): an unbounded wait on a
    site whose 429/403 cooldown is still armed spends the caller's entire budget
    asleep and the tool is abandoned mid-sleep, never having fetched anything.

    ``None`` (the default) keeps the original unbounded behaviour byte for byte —
    the politeness policy itself is unchanged, only its observability.
    """
    remaining = seconds_until_ready(site, min_interval=min_interval, url=url)
    if max_wait_s is not None and remaining > max_wait_s:
        return remaining
    if remaining > 0:
        _sleep(remaining)
    return remaining


def mark_hit(site: str) -> None:
    """Record that ``site`` was just fetched, resetting its inter-request window."""
    profiles.save_meta(site, last_fetch_ts=time.time())


def note_result(site: str, status: int | None, *, retry_after_s: float | None = None) -> None:
    """Record a request; only a successful response clears an existing cooldown."""
    now = time.time()
    if status in _BACKOFF_STATUSES:
        meta = profiles.load_meta(site)
        fails = meta.get("rl_consecutive_fails")
        fails = (fails if isinstance(fails, int) and fails > 0 else 0) + 1
        cooldown = min(BACKOFF_BASE_S * (2 ** min(fails - 1, 30)), BACKOFF_MAX_S)
        if isinstance(retry_after_s, (int, float)) and retry_after_s > 0:
            cooldown = max(cooldown, retry_after_s)
        until = max(now + cooldown, meta.get("rl_cooldown_until") or 0.0)
        profiles.save_meta(site, last_fetch_ts=now, rl_consecutive_fails=fails,
                           rl_cooldown_until=until)
    elif status is not None and 200 <= status < 400:
        profiles.save_meta(site, last_fetch_ts=now, rl_consecutive_fails=0,
                           rl_cooldown_until=0.0)
    else:
        profiles.save_meta(site, last_fetch_ts=now)
