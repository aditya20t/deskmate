from __future__ import annotations

import calendar
import io
import json
import re
import threading
import urllib.error
from datetime import date, datetime, time, timedelta

import pytest

from deskmate import profiles
from deskmate.profiles import coding_stats, problem_key, solved_problems

TODAY = date.today()
LEETCODE_API = "https://leetcode.com/graphql"
CODEFORCES_API = "https://codeforces.com/api/"
ATCODER_HISTORY = "https://atcoder.jp/users/alice/history/json"


def day(days_ago: int) -> str:
    return (TODAY - timedelta(days=days_ago)).isoformat()


def noon(days_ago: int) -> int:
    """Return the Unix time of local noon, ``days_ago`` days before today."""
    return int(datetime.combine(TODAY - timedelta(days=days_ago), time(12)).timestamp())


def utc_midnight(days_ago: int) -> int:
    return calendar.timegm((TODAY - timedelta(days=days_ago)).timetuple())


def http_error(url: str, code: int, body: dict | None = None) -> urllib.error.HTTPError:
    content = json.dumps(body).encode() if body else b""
    return urllib.error.HTTPError(url, code, "Error", None, io.BytesIO(content))


class Server:
    """Stands in for the network: answers each URL from ``routes`` and records the requests."""

    def __init__(self, routes: dict[str, object]) -> None:
        self.routes = routes
        self.requests: list[tuple[str, dict | None, dict | None]] = []

    def __call__(self, url: str, payload: dict | None = None, headers: dict | None = None):
        self.requests.append((url, payload, headers))
        if url not in self.routes:
            raise AssertionError(f"Unexpected request: {url}")
        reply = self.routes[url]
        if isinstance(reply, Exception):
            raise reply
        return reply if isinstance(reply, bytes) else json.dumps(reply).encode()


@pytest.fixture
def serve(monkeypatch):
    def install(routes: dict[str, object]) -> Server:
        server = Server(routes)
        monkeypatch.setattr(profiles, "_http", server)
        return server

    return install


def leetcode_reply() -> dict:
    return {
        "data": {
            "matchedUser": {
                "submitStatsGlobal": {
                    "acSubmissionNum": [
                        {"difficulty": "All", "count": 60},
                        {"difficulty": "Easy", "count": 30},
                        {"difficulty": "Medium", "count": 25},
                        {"difficulty": "Hard", "count": 5},
                    ]
                },
                "userCalendar": {
                    "submissionCalendar": json.dumps(
                        {
                            str(utc_midnight(1)): 3,
                            str(utc_midnight(2)): 4,
                            str(utc_midnight(364)): 1,
                            str(utc_midnight(365)): 9,
                        }
                    )
                },
            },
            "userContestRanking": {
                "rating": 1650.6,
                "attendedContestsCount": 2,
                "topPercentage": 12.3,
            },
            "userContestRankingHistory": [
                {
                    "attended": True,
                    "rating": 1720.2,
                    "contest": {"title": "Weekly Contest 400", "startTime": noon(30)},
                },
                {
                    "attended": False,
                    "rating": 1720.2,
                    "contest": {"title": "Weekly Contest 401", "startTime": noon(23)},
                },
                {
                    "attended": True,
                    "rating": 1650.6,
                    "contest": {"title": "Weekly Contest 402", "startTime": noon(16)},
                },
            ],
            "recentAcSubmissionList": [
                {"title": "Two Sum", "titleSlug": "two-sum", "timestamp": str(noon(1))},
                {
                    "title": "Valid Parentheses",
                    "titleSlug": "valid-parentheses",
                    "timestamp": str(noon(2)),
                },
                {"title": "Two Sum", "titleSlug": "two-sum", "timestamp": str(noon(3))},
            ],
        }
    }


def codeforces_routes() -> dict[str, object]:
    def accepted(problem: dict, when: int, verdict: str = "OK") -> dict:
        return {"creationTimeSeconds": when, "problem": problem, "verdict": verdict}

    cat = {"contestId": 1800, "index": "A", "name": "Is It a Cat?"}
    return {
        f"{CODEFORCES_API}user.info?handles=alice": {
            "status": "OK",
            "result": [{"handle": "alice", "rating": 1234, "maxRating": 1300, "rank": "pupil"}],
        },
        f"{CODEFORCES_API}user.rating?handle=alice": {
            "status": "OK",
            "result": [
                {
                    "contestName": "Codeforces Round 900 (Div. 2)",
                    "ratingUpdateTimeSeconds": noon(20),
                    "newRating": 1300,
                },
                {
                    "contestName": "Codeforces Round 910 (Div. 3)",
                    "ratingUpdateTimeSeconds": noon(10),
                    "newRating": 1234,
                },
            ],
        },
        f"{CODEFORCES_API}user.status?handle=alice": {
            "status": "OK",
            "result": [
                accepted(
                    {"contestId": 1800, "index": "B", "name": "Pairs"}, noon(1), "WRONG_ANSWER"
                ),
                accepted(cat, noon(1)),
                accepted({"contestId": 1799, "index": "C", "name": "Lexicographic"}, noon(2)),
                accepted(cat, noon(1) - 60),
                accepted({"problemsetName": "acmsguru", "index": "274", "name": "Spam"}, noon(3)),
                accepted({"contestId": 100001, "index": "D", "name": "Gym"}, noon(500)),
                {"creationTimeSeconds": noon(0), "problem": cat},  # still being judged
            ],
        },
    }


def atcoder_history() -> list[dict]:
    def contest(days_ago: int, rating: int, rated: bool = True, name_en: str = "") -> dict:
        end = datetime.combine(TODAY - timedelta(days=days_ago), time(22, 40)).astimezone()
        return {
            "IsRated": rated,
            "NewRating": rating,
            "ContestName": f"AtCoder Beginner Contest {400 - days_ago}",
            "ContestNameEn": name_en,
            "EndTime": end.isoformat(),
        }

    return [
        contest(400, 300),
        contest(20, 820),
        contest(13, 820, rated=False),
        contest(6, 812, name_en="Tokio Marine Programming Contest"),
    ]


def only(handles: dict[str, str], tmp_path, **options) -> dict:
    [entry] = coding_stats(handles, tmp_path / "cache", **options)
    return entry


def test_leetcode_stats(serve, tmp_path):
    server = serve({LEETCODE_API: leetcode_reply()})

    entry = only({"leetcode": "alice"}, tmp_path)

    assert entry["ok"] and not entry["stale"] and entry["error"] == ""
    assert entry["url"] == "https://leetcode.com/u/alice/"
    assert entry["solved"] == 60
    assert entry["breakdown"] == {"Easy": 30, "Medium": 25, "Hard": 5}
    assert (entry["rating"], entry["maxRating"], entry["rank"]) == (1651, 1720, "Top 12.3%")
    assert entry["contests"] == 2
    assert entry["ratingHistory"] == [
        {"date": day(30), "rating": 1720, "contest": "Weekly Contest 400"},
        {"date": day(16), "rating": 1651, "contest": "Weekly Contest 402"},
    ]
    assert entry["daily"] == {day(364): 1, day(2): 4, day(1): 3}
    assert entry["dailyKind"] == "submissions"
    assert entry["recent"] == [
        {"title": "Two Sum", "url": "https://leetcode.com/problems/two-sum/", "date": day(1)},
        {
            "title": "Valid Parentheses",
            "url": "https://leetcode.com/problems/valid-parentheses/",
            "date": day(2),
        },
    ]
    [(_, payload, headers)] = server.requests
    assert payload["variables"] == {"username": "alice"}
    assert headers == {"Referer": "https://leetcode.com/u/alice/"}
    assert datetime.fromisoformat(entry["fetchedAt"]).utcoffset() is not None


def test_leetcode_without_contests(serve, tmp_path):
    reply = leetcode_reply()
    reply["data"].update(userContestRanking=None, userContestRankingHistory=[])
    serve({LEETCODE_API: reply})

    entry = only({"leetcode": "alice"}, tmp_path)

    assert entry["ok"]
    assert (entry["rating"], entry["maxRating"], entry["rank"]) == (None, None, None)
    assert (entry["contests"], entry["ratingHistory"]) == (0, [])


def test_recent_keeps_the_ten_newest_problems(serve, tmp_path):
    reply = leetcode_reply()
    reply["data"]["recentAcSubmissionList"] = [
        {"title": f"Problem {n}", "titleSlug": f"problem-{n}", "timestamp": str(noon(n))}
        for n in range(20, 0, -1)
    ]
    serve({LEETCODE_API: reply})

    entry = only({"leetcode": "alice"}, tmp_path)

    assert [item["title"] for item in entry["recent"]] == [f"Problem {n}" for n in range(1, 11)]
    # Every accepted problem LeetCode shares is kept for marking solved problems, not just ten.
    assert len(entry["accepted"]) == 20


def test_codeforces_stats(serve, tmp_path):
    serve(codeforces_routes())

    entry = only({"codeforces": "alice"}, tmp_path)

    assert entry["ok"]
    assert entry["url"] == "https://codeforces.com/profile/alice"
    # 1800A twice, a wrong answer and a submission still in the queue count once or not at all.
    assert entry["solved"] == 4
    assert entry["breakdown"] == {}
    assert (entry["rating"], entry["maxRating"], entry["rank"]) == (1234, 1300, "pupil")
    assert entry["contests"] == 2
    assert entry["ratingHistory"] == [
        {"date": day(20), "rating": 1300, "contest": "Codeforces Round 900 (Div. 2)"},
        {"date": day(10), "rating": 1234, "contest": "Codeforces Round 910 (Div. 3)"},
    ]
    assert entry["daily"] == {day(3): 1, day(2): 1, day(1): 2}
    assert entry["dailyKind"] == "accepted"
    assert entry["accepted"] == [
        "https://codeforces.com/contest/1799/problem/C",
        "https://codeforces.com/contest/1800/problem/A",
        "https://codeforces.com/gym/100001/problem/D",
        "https://codeforces.com/problemsets/acmsguru/problem/99999/274",
    ]
    assert entry["recent"] == [
        {
            "title": "1800A - Is It a Cat?",
            "url": "https://codeforces.com/contest/1800/problem/A",
            "date": day(1),
        },
        {
            "title": "1799C - Lexicographic",
            "url": "https://codeforces.com/contest/1799/problem/C",
            "date": day(2),
        },
        {
            "title": "274 - Spam",
            "url": "https://codeforces.com/problemsets/acmsguru/problem/99999/274",
            "date": day(3),
        },
        {
            "title": "100001D - Gym",
            "url": "https://codeforces.com/gym/100001/problem/D",
            "date": day(500),
        },
    ]


def test_atcoder_stats(serve, tmp_path):
    serve({ATCODER_HISTORY: atcoder_history()})

    entry = only({"atcoder": "alice"}, tmp_path)

    assert entry["ok"]
    assert entry["url"] == "https://atcoder.jp/users/alice"
    assert (entry["solved"], entry["breakdown"], entry["recent"]) == (None, {}, [])
    assert (entry["rating"], entry["maxRating"], entry["rank"]) == (812, 820, "green")
    assert entry["contests"] == 3
    assert entry["ratingHistory"] == [
        {"date": day(400), "rating": 300, "contest": "AtCoder Beginner Contest 0"},
        {"date": day(20), "rating": 820, "contest": "AtCoder Beginner Contest 380"},
        {"date": day(6), "rating": 812, "contest": "Tokio Marine Programming Contest"},
    ]
    assert entry["daily"] == {day(20): 1, day(6): 1}
    assert entry["dailyKind"] == "contests"


def test_atcoder_account_without_contests(serve, tmp_path):
    serve({ATCODER_HISTORY: [], "https://atcoder.jp/users/alice": b"<html></html>"})

    entry = only({"atcoder": "alice"}, tmp_path)

    assert entry["ok"] and entry["error"] == ""
    assert (entry["rating"], entry["rank"], entry["contests"]) == (None, None, 0)


@pytest.mark.parametrize(
    ("rating", "color"),
    [(1, "gray"), (399, "gray"), (400, "brown"), (1599, "cyan"), (2799, "orange"), (3500, "red")],
)
def test_atcoder_colors(rating, color):
    assert profiles._atcoder_color(rating) == color


@pytest.mark.parametrize(
    ("platform", "routes", "message"),
    [
        (
            "leetcode",
            {
                LEETCODE_API: {
                    "errors": [{"message": "That user does not exist."}],
                    "data": {"matchedUser": None, "userContestRanking": None},
                }
            },
            "LeetCode has no user called alice.",
        ),
        (
            "codeforces",
            {
                f"{CODEFORCES_API}user.info?handles=alice": http_error(
                    "https://codeforces.com/api/user.info",
                    400,
                    {"status": "FAILED", "comment": "handles: User with handle alice not found"},
                )
            },
            "Codeforces has no user called alice.",
        ),
        (
            "atcoder",
            {
                ATCODER_HISTORY: [],
                "https://atcoder.jp/users/alice": http_error("https://atcoder.jp", 404),
            },
            "AtCoder has no user called alice.",
        ),
    ],
)
def test_missing_user(serve, tmp_path, platform, routes, message):
    serve(routes)

    entry = only({platform: "alice"}, tmp_path)

    assert not entry["ok"] and not entry["stale"]
    assert entry["error"] == message
    assert entry["solved"] is None and entry["daily"] == {} and entry["contests"] == 0
    assert entry["url"].endswith("/alice") or entry["url"].endswith("/alice/")
    assert not (tmp_path / "cache" / f"{platform}-alice.json").exists()


@pytest.mark.parametrize(
    ("failure", "message"),
    [
        (
            urllib.error.URLError(ConnectionRefusedError()),
            "Couldn't reach Codeforces. Check your connection.",
        ),
        (
            urllib.error.URLError(TimeoutError()),
            "Codeforces took too long to answer. Try again later.",
        ),
        (TimeoutError(), "Codeforces took too long to answer. Try again later."),
        (
            http_error("https://codeforces.com/api/user.info", 503),
            "Codeforces returned an error (HTTP 503). Try again later.",
        ),
        (
            http_error(
                "https://codeforces.com/api/user.info",
                400,
                {"status": "FAILED", "comment": "handles: Field should contain only letters"},
            ),
            "Codeforces refused the request: handles: Field should contain only letters",
        ),
        (
            b"<html>Down for maintenance</html>",
            "Couldn't read the reply from Codeforces. Its site may have changed.",
        ),
    ],
)
def test_failures_read_as_plain_words(serve, tmp_path, failure, message):
    serve({f"{CODEFORCES_API}user.info?handles=alice": failure})

    entry = only({"codeforces": "alice"}, tmp_path)

    assert (entry["ok"], entry["error"]) == (False, message)


def test_one_failing_platform_does_not_hide_the_others(serve, tmp_path):
    serve(
        {
            LEETCODE_API: leetcode_reply(),
            f"{CODEFORCES_API}user.info?handles=alice": urllib.error.URLError("offline"),
            ATCODER_HISTORY: atcoder_history(),
        }
    )

    entries = coding_stats(
        {"atcoder": "alice", "codeforces": "alice", "leetcode": "alice"}, tmp_path / "cache"
    )

    assert [(entry["platform"], entry["ok"]) for entry in entries] == [
        ("atcoder", True),
        ("codeforces", False),
        ("leetcode", True),
    ]


def test_platforms_are_fetched_in_parallel(serve, tmp_path, monkeypatch):
    routes = {LEETCODE_API: leetcode_reply(), ATCODER_HISTORY: atcoder_history()}
    routes.update(codeforces_routes())
    server = serve(routes)
    first_requests = {LEETCODE_API, ATCODER_HISTORY, f"{CODEFORCES_API}user.info?handles=alice"}
    all_started = threading.Barrier(len(first_requests), timeout=5)

    def wait_for_the_others(url, payload=None, headers=None):
        if url in first_requests:
            all_started.wait()  # Breaks, failing the fetch, unless all three are in flight.
        return server(url, payload, headers)

    monkeypatch.setattr(profiles, "_http", wait_for_the_others)

    entries = coding_stats(dict.fromkeys(profiles.PLATFORMS, "alice"), tmp_path / "cache")

    assert [entry["error"] for entry in entries] == ["", "", ""]


def test_unknown_platforms_and_blank_handles_are_ignored(serve, tmp_path):
    server = serve({LEETCODE_API: leetcode_reply()})

    entries = coding_stats(
        {"topcoder": "alice", "leetcode": " alice ", "atcoder": "  "}, tmp_path / "cache"
    )

    assert [(entry["platform"], entry["handle"]) for entry in entries] == [("leetcode", "alice")]
    assert [url for url, _, _ in server.requests] == [LEETCODE_API]
    assert coding_stats({"topcoder": "alice"}, tmp_path / "cache") == []


def test_cache_is_reused_while_fresh(serve, tmp_path):
    server = serve({ATCODER_HISTORY: atcoder_history()})

    first = only({"atcoder": "alice"}, tmp_path)
    again = only({"atcoder": "alice"}, tmp_path)

    assert again == first
    assert len(server.requests) == 1


@pytest.mark.parametrize(
    "options", [{"refresh": True}, {"max_age": timedelta(0)}], ids=["refresh", "expired"]
)
def test_cache_is_refetched_on_refresh_or_when_old(serve, tmp_path, options):
    server = serve({ATCODER_HISTORY: atcoder_history()})
    only({"atcoder": "alice"}, tmp_path)
    server.routes[ATCODER_HISTORY] = atcoder_history()[:1]

    entry = only({"atcoder": "alice"}, tmp_path, **options)

    assert len(server.requests) == 2
    assert entry["contests"] == 1


def test_failed_fetch_falls_back_to_the_cache(serve, tmp_path):
    server = serve({ATCODER_HISTORY: atcoder_history()})
    cached = only({"atcoder": "alice"}, tmp_path)
    server.routes[ATCODER_HISTORY] = urllib.error.URLError("offline")

    entry = only({"atcoder": "alice"}, tmp_path, refresh=True)

    assert entry == {
        **cached,
        "stale": True,
        "error": "Couldn't reach AtCoder. Check your connection.",
    }
    assert only({"atcoder": "alice"}, tmp_path) == cached  # The stale copy is not saved.


def test_damaged_cache_is_fetched_again(serve, tmp_path):
    server = serve({ATCODER_HISTORY: atcoder_history()})
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "atcoder-alice.json").write_text('{"fetchedAt": "yesterday"}')

    entry = only({"atcoder": "alice"}, tmp_path)

    assert entry["ok"] and entry["contests"] == 3
    assert len(server.requests) == 1


def test_cache_is_private(serve, tmp_path):
    serve({"https://atcoder.jp/users/..%2Falice/history/json": atcoder_history()})
    cache = tmp_path / "data" / "profiles"

    coding_stats({"atcoder": "../alice"}, cache)

    assert cache.stat().st_mode & 0o777 == 0o700
    [saved] = cache.iterdir()
    assert saved.name == "atcoder-..%2Falice.json"
    assert saved.stat().st_mode & 0o777 == 0o600


def test_http_sends_only_what_it_must(monkeypatch):
    sent = []

    def urlopen(request, timeout):
        sent.append((request, timeout))
        return io.BytesIO(b"{}")

    monkeypatch.setattr(profiles.urllib.request, "urlopen", urlopen)

    assert profiles._http("https://example.com/get") == b"{}"
    profiles._http("https://example.com/post", {"query": "q"}, {"Referer": "https://example.com/"})

    (get, get_timeout), (post, _) = sent
    assert get.get_method() == "GET" and get.data is None
    assert get.header_items() == [("User-agent", "deskmate")]
    assert get_timeout == 20
    assert post.get_method() == "POST"
    assert json.loads(post.data) == {"query": "q"}
    assert dict(post.header_items()) == {
        "User-agent": "deskmate",
        "Referer": "https://example.com/",
        "Content-type": "application/json",
    }


@pytest.mark.parametrize(
    ("url", "key"),
    [
        ("https://leetcode.com/problems/two-sum/", "leetcode/two-sum"),
        ("https://www.leetcode.com/problems/Two-Sum/description/?envType=x", "leetcode/two-sum"),
        ("http://leetcode.com/problems/two-sum", "leetcode/two-sum"),
        ("https://leetcode.com/u/alice/", None),
        ("https://leetcode.cn/problems/two-sum/", None),
        ("https://codeforces.com/problemset/problem/1800/a", "codeforces/1800/A"),
        ("https://codeforces.com/contest/1800/problem/A", "codeforces/1800/A"),
        ("https://codeforces.com/gym/100001/problem/D", "codeforces/100001/D"),
        (
            "https://codeforces.com/problemsets/acmsguru/problem/99999/274",
            "codeforces/acmsguru/274",
        ),
        ("https://codeforces.com/profile/alice", None),
        ("https://example.com/problems/two-sum/", None),
        ("not a link", None),
        ("https://[bad/problems/x", None),
    ],
)
def test_problem_keys(url, key):
    assert problem_key(url) == key


def test_solved_problems_come_from_the_cache_alone(serve, tmp_path):
    reply = leetcode_reply()
    serve({LEETCODE_API: reply})
    only({"leetcode": "alice"}, tmp_path)
    serve({})  # any request now fails the test

    handles = {"leetcode": " alice ", "codeforces": "nobody", "atcoder": ""}
    assert solved_problems(handles, tmp_path / "cache") == {
        "leetcode/two-sum",
        "leetcode/valid-parentheses",
    }
    assert solved_problems({}, tmp_path / "cache") == frozenset()
    assert solved_problems({"leetcode": "alice"}, tmp_path / "missing") == frozenset()


def test_a_cache_from_before_solved_problems_counts_none(serve, tmp_path):
    serve({LEETCODE_API: leetcode_reply()})
    only({"leetcode": "alice"}, tmp_path)
    [path] = (tmp_path / "cache").iterdir()
    entry = json.loads(path.read_text())
    del entry["accepted"]
    path.write_text(json.dumps(entry))
    assert solved_problems({"leetcode": "alice"}, tmp_path / "cache") == frozenset()
    path.write_text(json.dumps(entry | {"accepted": "not a list"}))
    assert solved_problems({"leetcode": "alice"}, tmp_path / "cache") == frozenset()


@pytest.mark.parametrize(
    ("platform", "text", "handle"),
    [
        ("leetcode", "  alice ", "alice"),
        ("leetcode", "@alice", "alice"),
        ("leetcode", "https://leetcode.com/u/alice/", "alice"),
        ("leetcode", "leetcode.com/alice", "alice"),
        ("codeforces", "https://www.codeforces.com/profile/a.b-c_d", "a.b-c_d"),
        ("atcoder", "https://atcoder.jp/users/alice?lang=en", "alice"),
        ("atcoder", "   ", ""),
    ],
)
def test_a_username_or_a_link_to_the_profile_gives_the_username(platform, text, handle):
    assert profiles.handle_from(platform, text) == handle


@pytest.mark.parametrize(
    ("platform", "text", "message"),
    [
        ("leetcode", "codeforces.com/profile/alice", "That isn't a link to a LeetCode profile."),
        ("codeforces", "https://codeforces.com/", "That isn't a link to a Codeforces profile."),
        ("atcoder", "alice bob", "A username on AtCoder has only letters, digits, _, . and -."),
    ],
)
def test_anything_else_is_refused_in_plain_words(platform, text, message):
    with pytest.raises(ValueError, match=re.escape(message)):
        profiles.handle_from(platform, text)


def test_a_username_is_looked_up_before_it_is_saved(serve, tmp_path):
    cache = tmp_path / "cache"
    serve({LEETCODE_API: {"data": {"matchedUser": None}}})
    assert (
        profiles.check_handle("leetcode", "nobody", cache) == "LeetCode has no user called nobody."
    )

    # A site that can't be reached doesn't stop the save: Progress says so until it answers.
    serve({LEETCODE_API: urllib.error.URLError(OSError("offline"))})
    assert profiles.check_handle("leetcode", "alice", cache) == ""

    # What the site shared is kept, so Progress shows it without asking again.
    serve({LEETCODE_API: leetcode_reply()})
    assert profiles.check_handle("leetcode", "alice", cache) == ""
    serve({})
    (entry,) = coding_stats({"leetcode": "alice"}, cache)
    assert (entry["ok"], entry["solved"]) == (True, 60)
