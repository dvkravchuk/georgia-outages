"""Requests that are tried again. Sites that answer only to Georgia: several proxies at once, the first answer wins."""
from __future__ import annotations

import json
import os
import queue
import re
import threading
import time
import urllib.error
import urllib.request

TOTAL_SECONDS = 50  # MCP clients often give up on a call after 60
TRY_SECONDS = 20  # free proxies often accept a connection only after several seconds
STAGGER = 1.5  # no answer for this long: start one more connection beside the others
PER_PROXY = 3  # connections at once through one proxy
SAME_PROXY_TRIES = 3
DIRECT_TRIES = 4  # without a proxy; these sites usually answer in 1 to 5 seconds
DIRECT_STAGGER = 7
PAUSE = 0.5
PASSING = (404, 502, 503, 504)  # some of Energo-Pro's own backends answer 404

last_good: str | None = None


class NoAnswer(Exception):
    pass


def deadline() -> float:
    return time.monotonic() + TOTAL_SECONDS


def routes() -> list[str | None]:
    """GEORGIA_PROXIES in order, without repeats. [None] when it is not set: the usual connection."""
    found = []
    for number, item in enumerate(filter(None, re.split(r"[,\s]+", os.environ.get("GEORGIA_PROXIES", ""))), 1):
        if item != "direct" and "://" not in item:
            item = "http://" + item
        if item != "direct" and not item.startswith("http://"):
            raise ValueError(f"GEORGIA_PROXIES: number {number} is not an http:// proxy")
        if item not in found:
            found.append(item)
    return found or [None]


def once(request: urllib.request.Request, route: str | None, until: float, done: threading.Event):
    if route is None:
        opener = urllib.request.build_opener()
    else:
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({} if route == "direct" else {"http": route, "https": route}))
    # A request remembers the proxy it went through, so every try gets its own.
    fresh = urllib.request.Request(request.full_url, data=request.data, headers=dict(request.header_items()))
    until = min(until, time.monotonic() + TRY_SECONDS)
    body = b""
    with opener.open(fresh, timeout=max(0.1, until - time.monotonic())) as response:
        while chunk := response.read1(65536):
            body += chunk
            if done.is_set() or time.monotonic() > until:  # the socket's timeout does not stop a slow trickle
                raise TimeoutError
    return body.decode() if fresh.get_header("Accept") == "text/html" else json.loads(body)


def reason(problem: Exception) -> str:
    """Without the proxy's address: it may hold a password."""
    if isinstance(problem, urllib.error.HTTPError):
        return f"HTTP {problem.code}"
    if isinstance(problem, urllib.error.URLError) and isinstance(problem.reason, Exception):
        problem = problem.reason
    refused = re.search(r"Tunnel connection failed: (\d+)", str(problem))
    return f"proxy refused with {refused[1]}" if refused else type(problem).__name__


def visit(request, way: str | None, tries: int, until: float, done: threading.Event, results: queue.SimpleQueue) -> None:
    """One connection's work: puts (way, answer, None) or (way, None, reasons) in the results."""
    reasons = []
    for _ in range(tries):
        try:
            return results.put((way, once(request, way, until, done), None))
        except Exception as problem:  # a proxy may fail in any way
            reasons.append(reason(problem))
            if not (isinstance(problem, urllib.error.HTTPError) and problem.code in PASSING):
                break
        if done.wait(PAUSE) or time.monotonic() >= until:
            break
    results.put((way, None, reasons))


def fetch(request: urllib.request.Request, until: float | None = None, georgian: bool = True):
    """georgian: through GEORGIA_PROXIES, again and again until the deadline.
    Otherwise over the usual connection, at most DIRECT_TRIES times, waiting longer after each failure."""
    global last_good
    until = until or deadline()
    ways = routes() if georgian else [None]
    stagger = STAGGER if georgian else DIRECT_STAGGER
    if georgian and last_good in ways:
        ways.remove(last_good)
        ways.insert(0, last_good)
    reasons: dict[str, None] = {}  # in order, without repeats
    running = dict.fromkeys(ways, 0)
    results: queue.SimpleQueue = queue.SimpleQueue()
    done = threading.Event()  # tells the slower connections to stop
    started, next_start = 0, 0.0
    try:
        while (now := time.monotonic()) < until:
            more = georgian or started < DIRECT_TRIES
            if more and now >= next_start:
                way = ways[started % len(ways)]
                if running[way] < PER_PROXY:
                    running[way] += 1
                    tries = SAME_PROXY_TRIES if georgian else 1
                    threading.Thread(target=visit, args=(request, way, tries, until, done, results), daemon=True).start()
                started += 1
                next_start = now + stagger
                continue
            if not more and not any(running.values()):
                break
            try:
                way, answer, failed = results.get(timeout=(min(next_start, until) if more else until) - now)
            except queue.Empty:
                continue
            if failed is None:
                if georgian:
                    last_good = way
                return answer
            running[way] -= 1
            reasons.update(dict.fromkeys(failed))
            pause = PAUSE * 2 ** started if not georgian else PAUSE if started >= len(ways) else 0
            next_start = time.monotonic() + pause
        raise NoAnswer(f"{len(ways)} connection(s), no good answer: {', '.join(reasons) or 'timeout'}")
    finally:
        done.set()
