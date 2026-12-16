"""Public competitive programming stats from LeetCode, Codeforces and AtCoder.

Everything comes from public profiles, without a login. Each platform is cached on its own.
"""

from __future__ import annotations

import contextlib
import json
import re
import urllib.error
import urllib.request
from collections import Counter
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, NamedTuple
from urllib.parse import quote, urlencode, urlsplit

from .files import StudyFileError, write_text

PLATFORMS = ("leetcode", "codeforces", "atcoder")

_USER_AGENT = "deskmate"
_TIMEOUT_SECONDS = 20
_DAYS = 365
_RECENT_LIMIT = 10
_CODEFORCES_GYM_START = 100_000  # Gym contests are numbered above every regular contest.
_ATCODER_COLORS = (
    (2800, "red"),
    (2400, "orange"),
    (2000, "yellow"),
    (1600, "blue"),
    (1200, "cyan"),
    (800, "green"),
    (400, "brown"),
    (0, "gray"),
)
_LEETCODE_QUERY = """
query profile($username: String!) {
  matchedUser(username: $username) {
    submitStatsGlobal { acSubmissionNum { difficulty count } }
    userCalendar { submissionCalendar }
  }
  userContestRanking(username: $username) { rating attendedContestsCount topPercentage }
  userContestRankingHistory(username: $username) { attended rating contest { title startTime } }
  recentAcSubmissionList(username: $username, limit: 20) { title titleSlug timestamp }
}
"""


class _StatsError(Exception):
    """A failed fetch, already explained in plain words."""


class _UnknownUser(_StatsError):
    """The site has no user by that name."""


class _Site(NamedTuple):
    name: str
    profile_url: str  # "{}" marks the handle
    daily_kind: str
    fetch: Callable[[str], dict[str, Any]]


def coding_stats(
    handles: dict[str, str],
    cache_dir: Path,
    *,
    refresh: bool = False,
    max_age: timedelta = timedelta(hours=1),
) -> list[dict[str, Any]]:
    """Return one entry per known platform in ``handles``, in the same order.

    Platforms are fetched in parallel. A cached entry younger than ``max_age`` is reused
    unless ``refresh`` is set; a failed fetch falls back to the cached entry, marked stale.
    """
    wanted = [
        (platform, handle)
        for platform, raw in handles.items()
        if platform in PLATFORMS and (handle := raw.strip())
    ]
    if not wanted:
        return []
    cache_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=len(wanted)) as pool:
        futures = [
            pool.submit(_platform_stats, platform, handle, cache_dir, refresh, max_age)
            for platform, handle in wanted
        ]
        return [future.result() for future in futures]


def solved_problems(handles: dict[str, str], cache_dir: Path) -> frozenset[str]:
    """The problems the learner's profiles show as solved, as ``problem_key`` values.

    Reads only what the last fetch cached, so it never waits on the network. LeetCode shares only
    the latest accepted submissions; Codeforces shares every one.
    """
    solved: set[str] = set()
    for platform, raw in handles.items():
        handle = raw.strip()
        if platform not in PLATFORMS or not handle:
            continue
        entry = _read_cache(_cache_path(cache_dir, platform, handle)) or {}
        accepted = entry.get("accepted", [])
        if isinstance(accepted, list):
            solved.update(key for url in accepted if (key := problem_key(str(url))))
    return frozenset(solved)


def daily_activity(handles: dict[str, str], cache_dir: Path) -> dict[str, int]:
    """Submissions or solves a day across the learner's profiles, from the cache alone."""
    days: Counter[str] = Counter()
    for platform, raw in handles.items():
        handle = raw.strip()
        if platform not in PLATFORMS or not handle or platform == "atcoder":
            continue  # AtCoder's days are contest days, not practice
        entry = _read_cache(_cache_path(cache_dir, platform, handle)) or {}
        daily = entry.get("daily", {})
        if isinstance(daily, dict):
            days.update({str(day): int(count) for day, count in daily.items() if count})
    return dict(days)


def problem_key(url: str) -> str | None:
    """Name a LeetCode or Codeforces problem the same way whichever link style points to it,
    such as "leetcode/two-sum" or "codeforces/1800/A". None for any other link."""
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return None
    host = parts.netloc.lower().removeprefix("www.")
    path = [part for part in parts.path.split("/") if part]
    if host == "leetcode.com" and len(path) >= 2 and path[0] == "problems":
        return f"leetcode/{path[1].lower()}"
    if host != "codeforces.com" or len(path) < 4:
        return None
    if path[:2] == ["problemset", "problem"]:
        return f"codeforces/{path[2]}/{path[3].upper()}"
    if path[0] in {"contest", "gym"} and path[2] == "problem":
        return f"codeforces/{path[1]}/{path[3].upper()}"
    if path[0] == "problemsets" and len(path) >= 5 and path[2] == "problem":
        return f"codeforces/{path[1]}/{path[4].upper()}"
    return None


def site_name(platform: str) -> str:
    return _SITES[platform].name


def handle_from(platform: str, text: str) -> str:
    """The username in what the learner typed: the name itself, or a link to their profile on
    the site. "" for nothing. Raises ValueError, in plain words, for anything else."""
    text = text.strip()
    if not text:
        return ""
    name = _SITES[platform].name
    if "/" in text:
        host, section = _PROFILE_LINKS[platform]
        wrong = ValueError(f"That isn't a link to a {name} profile.")
        try:
            parts = urlsplit(text if "://" in text else f"https://{text}")
        except ValueError:
            raise wrong from None
        path = [part for part in parts.path.split("/") if part]
        if parts.netloc.lower().removeprefix("www.") != host or not path:
            raise wrong
        # LeetCode's older profile links have no /u/ before the name.
        text = path[1] if path[0] == section and len(path) > 1 else path[0]
    text = text.removeprefix("@")
    if not _HANDLE.fullmatch(text):
        raise ValueError(f"A username on {name} has only letters, digits, _, . and -.")
    return text


def check_handle(platform: str, handle: str, cache_dir: Path) -> str:
    """Look a username up before it is saved: why to refuse it, or "" to save it. A site that
    can't be reached doesn't stop the save; Progress says what went wrong until it answers."""
    cache_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        _fetch(platform, handle, _cache_path(cache_dir, platform, handle))
    except _UnknownUser as exc:
        return str(exc)
    except Exception:
        return ""
    return ""


def _cache_path(cache_dir: Path, platform: str, handle: str) -> Path:
    return cache_dir / f"{platform}-{quote(handle, safe='')}.json"


def _platform_stats(
    platform: str, handle: str, cache_dir: Path, refresh: bool, max_age: timedelta
) -> dict[str, Any]:
    site = _SITES[platform]
    path = _cache_path(cache_dir, platform, handle)
    cached = _read_cache(path)
    if cached and not refresh and _age(cached) < max_age:
        return cached
    try:
        return _fetch(platform, handle, path)
    except Exception as exc:  # One platform failing must never hide the others.
        error = _explain(site.name, exc)
        if cached:
            return {**cached, "stale": True, "error": error}
        return _entry(platform, handle, ok=False, error=error)


def _fetch(platform: str, handle: str, path: Path) -> dict[str, Any]:
    entry = _entry(platform, handle, **_SITES[platform].fetch(handle))
    with contextlib.suppress(StudyFileError):  # The cache only saves time.
        write_text(path, json.dumps(entry))
    return entry


def _entry(platform: str, handle: str, **fields: Any) -> dict[str, Any]:
    """Return a complete entry with no stats, updated with ``fields``."""
    site = _SITES[platform]
    return {
        "platform": platform,
        "handle": handle,
        "url": _profile_url(platform, handle),
        "ok": True,
        "stale": False,
        "error": "",
        "fetchedAt": _now().isoformat(timespec="seconds"),
        "solved": None,
        "breakdown": {},
        "rating": None,
        "maxRating": None,
        "rank": None,
        "contests": 0,
        "ratingHistory": [],
        "daily": {},
        "dailyKind": site.daily_kind,
        "recent": [],
        "accepted": [],  # the page of every solved problem the site shares
        **fields,
    }


def _explain(site: str, exc: Exception) -> str:
    """Put a failed fetch in plain words."""
    if isinstance(exc, _StatsError):
        return str(exc)
    if isinstance(exc, urllib.error.HTTPError):
        return f"{site} returned an error (HTTP {exc.code}). Try again later."
    reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
    if isinstance(reason, TimeoutError):
        return f"{site} took too long to answer. Try again later."
    if isinstance(exc, OSError):
        return f"Couldn't reach {site}. Check your connection."
    return f"Couldn't read the reply from {site}. Its site may have changed."


def _read_cache(path: Path) -> dict[str, Any] | None:
    """Return the cached entry, or None when it is missing or damaged."""
    try:
        entry = json.loads(path.read_text(encoding="utf-8"))
        _age(entry)  # The caller relies on a readable fetchedAt.
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return entry


def _age(entry: dict[str, Any]) -> timedelta:
    return _now() - datetime.fromisoformat(entry["fetchedAt"])


def _leetcode(handle: str) -> dict[str, Any]:
    payload = {"query": _LEETCODE_QUERY, "variables": {"username": handle}}
    referer = {"Referer": _profile_url("leetcode", handle)}
    data = json.loads(_http("https://leetcode.com/graphql", payload, referer))["data"]
    user = data["matchedUser"]
    if user is None:
        raise _UnknownUser(f"LeetCode has no user called {handle}.")
    solved = {
        row["difficulty"]: row["count"] for row in user["submitStatsGlobal"]["acSubmissionNum"]
    }
    ranking = data["userContestRanking"] or {}
    contests = [row for row in data["userContestRankingHistory"] or [] if row["attended"]]
    calendar = json.loads(user["userCalendar"]["submissionCalendar"])
    top = ranking.get("topPercentage")
    return {
        "solved": solved["All"],
        "breakdown": {level: solved.get(level, 0) for level in ("Easy", "Medium", "Hard")},
        "rating": round(ranking["rating"]) if ranking else None,
        "maxRating": max((round(row["rating"]) for row in contests), default=None),
        "rank": None if top is None else f"Top {top:g}%",
        "contests": ranking.get("attendedContestsCount", 0),
        "ratingHistory": [
            {
                "date": _local_day(row["contest"]["startTime"]),
                "rating": round(row["rating"]),
                "contest": row["contest"]["title"],
            }
            for row in contests
        ],
        # LeetCode counts submissions per UTC day, so its days cannot be moved to local time.
        "daily": _last_year((_utc_day(int(day)), count) for day, count in calendar.items()),
        "recent": _recent(
            (
                int(row["timestamp"]),
                row["title"],
                f"https://leetcode.com/problems/{row['titleSlug']}/",
            )
            for row in data["recentAcSubmissionList"] or []
        ),
        "accepted": sorted(
            {
                f"https://leetcode.com/problems/{row['titleSlug']}/"
                for row in data["recentAcSubmissionList"] or []
            }
        ),
    }


def _codeforces(handle: str) -> dict[str, Any]:
    info = _codeforces_api("user.info", handle)[0]
    contests = _codeforces_api("user.rating", handle)
    solves = [
        (submission["creationTimeSeconds"], *_codeforces_problem(submission["problem"]))
        for submission in _codeforces_api("user.status", handle)
        if submission.get("verdict") == "OK"
    ]
    return {
        "solved": len({url for _, _, url in solves}),
        "rating": info.get("rating"),
        "maxRating": info.get("maxRating"),
        "rank": info.get("rank"),
        "contests": len(contests),
        "ratingHistory": [
            {
                "date": _local_day(row["ratingUpdateTimeSeconds"]),
                "rating": row["newRating"],
                "contest": row["contestName"],
            }
            for row in contests
        ],
        "daily": _last_year((_local_day(when), 1) for when, _, _ in solves),
        "recent": _recent(solves),
        "accepted": sorted({url for _, _, url in solves}),
    }


def _codeforces_api(method: str, handle: str) -> Any:
    """Return the result of a Codeforces API method about one user."""
    # user.info takes a list of handles; the other methods take one.
    query = urlencode({"handles" if method == "user.info" else "handle": handle})
    try:
        reply = json.loads(_http(f"https://codeforces.com/api/{method}?{query}"))
    except urllib.error.HTTPError as exc:
        if exc.code != 400:
            raise
        reply = json.load(exc)  # Codeforces explains a refusal, such as a missing user, in JSON.
    if reply["status"] != "OK":
        comment = reply.get("comment", "")
        if comment.endswith("not found"):
            raise _UnknownUser(f"Codeforces has no user called {handle}.")
        raise _StatsError(f"Codeforces refused the request: {comment}")
    return reply["result"]


def _codeforces_problem(problem: dict[str, Any]) -> tuple[str, str]:
    """Return a problem's title, such as "1800A - Is It a Cat?", and its page."""
    contest, index, name = problem.get("contestId"), problem["index"], problem["name"]
    if contest is None:  # Archive problems, such as acmsguru, belong to no contest.
        archive = problem["problemsetName"]
        return f"{index} - {name}", (
            f"https://codeforces.com/problemsets/{archive}/problem/99999/{index}"
        )
    section = "gym" if contest > _CODEFORCES_GYM_START else "contest"
    return f"{contest}{index} - {name}", (
        f"https://codeforces.com/{section}/{contest}/problem/{index}"
    )


def _atcoder(handle: str) -> dict[str, Any]:
    profile = _profile_url("atcoder", handle)
    history = json.loads(_http(f"{profile}/history/json"))
    if not history:
        # A new account has no history either; only a missing user's profile page is a 404.
        try:
            _http(profile)
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                raise _UnknownUser(f"AtCoder has no user called {handle}.") from None
            raise
    rated = [row for row in history if row["IsRated"]]
    days = [_local_day(datetime.fromisoformat(row["EndTime"]).timestamp()) for row in rated]
    rating = rated[-1]["NewRating"] if rated else None
    return {
        "rating": rating,
        "maxRating": max((row["NewRating"] for row in rated), default=None),
        "rank": None if rating is None else _atcoder_color(rating),
        "contests": len(rated),
        "ratingHistory": [
            {
                "date": day,
                "rating": row["NewRating"],
                "contest": row["ContestNameEn"] or row["ContestName"],
            }
            for day, row in zip(days, rated, strict=True)
        ],
        "daily": _last_year((day, 1) for day in days),
    }


def _atcoder_color(rating: int) -> str:
    """Return the color AtCoder shows for a rating, its counterpart of a rank."""
    return next(color for floor, color in _ATCODER_COLORS if rating >= floor)


def _http(
    url: str, payload: dict[str, Any] | None = None, headers: dict[str, str] | None = None
) -> bytes:
    """Return the body of a GET, or of a POST of ``payload`` as JSON. Raises on HTTP errors."""
    request_headers = {"User-Agent": _USER_AGENT, **(headers or {})}
    data = None
    if payload is not None:
        data = json.dumps(payload).encode()
        request_headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=request_headers)
    with urllib.request.urlopen(request, timeout=_TIMEOUT_SECONDS) as response:
        return response.read()


def _profile_url(platform: str, handle: str) -> str:
    return _SITES[platform].profile_url.format(quote(handle, safe=""))


def _last_year(days: Iterable[tuple[str, int]]) -> dict[str, int]:
    """Total ``(day, count)`` pairs per day over the last year, oldest day first."""
    since = (date.today() - timedelta(days=_DAYS - 1)).isoformat()
    totals: Counter[str] = Counter()
    for day, count in days:
        if day >= since:
            totals[day] += count
    return dict(sorted(totals.items()))


def _recent(solves: Iterable[tuple[float, str, str]]) -> list[dict[str, str]]:
    """Return the newest ``(time, title, url)`` solves, one per problem, newest first."""
    latest: dict[str, dict[str, str]] = {}
    for when, title, url in sorted(solves, reverse=True):
        latest.setdefault(url, {"title": title, "url": url, "date": _local_day(when)})
    return list(latest.values())[:_RECENT_LIMIT]


def _local_day(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp).date().isoformat()


def _utc_day(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp, UTC).date().isoformat()


def _now() -> datetime:
    return datetime.now().astimezone()


_HANDLE = re.compile(r"[A-Za-z0-9_.-]{1,40}")
_PROFILE_LINKS = {  # a profile link's site, and the part of the path before the username
    "leetcode": ("leetcode.com", "u"),
    "codeforces": ("codeforces.com", "profile"),
    "atcoder": ("atcoder.jp", "users"),
}
_SITES = {
    "leetcode": _Site("LeetCode", "https://leetcode.com/u/{}/", "submissions", _leetcode),
    "codeforces": _Site("Codeforces", "https://codeforces.com/profile/{}", "accepted", _codeforces),
    "atcoder": _Site("AtCoder", "https://atcoder.jp/users/{}", "contests", _atcoder),
}
