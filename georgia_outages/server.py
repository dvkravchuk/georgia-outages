"""MCP server: planned and current power, gas and water outages for an address in Georgia."""
from __future__ import annotations

import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

from mcp.server import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.requests import Request
from starlette.responses import PlainTextResponse

from . import apify, sources
from .places import MAYBE, NO, YES, Address, AddressError, find_address, spot_fits, street_fits
from .sources import TBILISI_TIME, Notice

CACHE_SECONDS = 300
ONGOING_HOURS = 24  # how long a notice without an end time is believed
STALE_SECONDS = 24 * 3600  # how old a list may be shown when the supplier does not answer
MAX_ROWS = 30  # all that are announced, unless there is a flood of them

cache: dict[tuple[str, str], tuple[float, list[Notice]]] = {}
locks: dict[tuple[str, str], threading.Lock] = {}
pool = ThreadPoolExecutor(max_workers=8)
mcp = MCPServer("georgia-outages")


def load(name: str, fetch, city: str) -> tuple[list[Notice], float | None, str]:
    """The supplier's notices, when they were read and, if it does not answer now, the error.
    With an error the notices are the last ones it gave, or none."""
    key = (name, city)
    with locks.setdefault(key, threading.Lock()):
        read, notices = cache.get(key, (None, []))
        if read and time.time() - read < CACHE_SECONDS:
            return notices, read, ""
        try:
            notices = fetch(city)
        except Exception as problem:  # a supplier may fail in any way; the others must go on
            error = f"{type(problem).__name__}: {problem}".rstrip(": ")[:200]
            print(f"{name}: {error}", file=sys.stderr, flush=True)
            return (notices, read, error) if read and time.time() - read < STALE_SECONDS else ([], None, error)
        if isinstance(notices, sources.Partial):  # not kept: the next call may get the rest
            print(f"{name}: {notices.why}", file=sys.stderr, flush=True)
            return notices, None, f"incomplete list: {notices.why}"[:200]
        cache[key] = (time.time(), notices)
        return notices, cache[key][0], ""


def level(address: Address, notice: Notice) -> int:
    best = max([notice.whole, *(spot_fits(address, s) for s in notice.spots)])
    if best == NO and notice.note and address.street and not address.village:
        # The long wording may name a street the title does not. A title with our street
        # and another house has already answered the question.
        anywhere = Address(address.city, (), "", address.street, "", address.rivals)
        if not any(spot_fits(anywhere, s) for s in notice.spots):
            best = min(MAYBE, street_fits(anywhere, notice.note))
    return best


def is_coming(notice: Notice, now: float) -> bool:
    if notice.end:
        return notice.end >= now
    return bool(notice.start) and notice.start >= now - ONGOING_HOURS * 3600


def iso(moment: float | None) -> str | None:
    return datetime.fromtimestamp(moment, TBILISI_TIME).isoformat(timespec="minutes") if moment else None


def describe(notice: Notice, source: str, sure: int) -> dict:
    row = {"start": iso(notice.start), "end": iso(notice.end), "type": "planned" if notice.planned else "emergency",
           "source": source, "match": "exact" if sure == YES else "possible"}
    if sure != YES:
        row["notice"] = notice.text[:200]
    return {k: v for k, v in row.items() if v is not None}


def report(address: Address) -> dict:
    now, wanted = time.time(), sources.services(address.city)
    answers = {name: pool.submit(load, name, fetch, address.city) for s in wanted for name, fetch in s.sources}
    result = {"address": address.describe()}
    for service in wanted:
        rows, checked, errors, as_of = [], [], {}, {}
        for name, _ in service.sources:
            notices, read, error = answers[name].result()
            if not error:
                checked.append(name)
            else:
                errors[name] = error
                if read:
                    as_of[name] = iso(read)
            rows += [(-sure, n.start or 0, describe(n, name, sure))
                     for n in notices if is_coming(n, now) and (sure := level(address, n))]
        rows.sort(key=lambda r: r[:2])
        about = {"status": "outage" if rows else "unknown" if errors or service.missing else "clear"}
        if service.missing and not rows:
            about["reason"] = service.missing
        if rows:
            about["outages"] = [row for *_, row in rows[:MAX_ROWS]]
        if len(rows) > MAX_ROWS:
            about["more"] = len(rows) - MAX_ROWS
        if checked:
            about["checked"] = checked
        if errors:
            about["failed"], about["errors"] = list(errors), errors
        if as_of:
            about["as_of"] = as_of
        result[service.name] = about
    return result


@mcp.tool(structured_output=False)
def check_outages(city: str, street: str = "", house: str = "", village: str = "") -> str:
    """Current and announced power, gas and water outages for an address in Georgia (the country). Returns JSON.
    Names in Russian, English or Georgian; write names from other languages in Latin letters.
    For a village, city is its municipality centre and village is its name.
    status: outage, clear (the suppliers list none) or unknown (not checked, or not everything is published: never say that there is no outage).
    as_of: that supplier did not answer now, this is its last list, read at that time: say so.
    match "possible" may be about another place: judge it by the Georgian notice.
    Answer the user in the language of the conversation, not with raw JSON."""
    try:
        answer = report(find_address(city, street, house, village))
        if any("checked" in about for about in answer.values()):  # at least one supplier has answered
            apify.charge()
    except AddressError as problem:
        answer = problem.answer
    return json.dumps(answer, ensure_ascii=False, separators=(",", ":"))


@mcp.custom_route("/", methods=["GET"])
async def ready(_: Request) -> PlainTextResponse:
    """Hosts such as Apify ask for this page to see that the server is up."""
    return PlainTextResponse("georgia-outages: the MCP endpoint is /mcp")


def main() -> None:
    if "--http" in sys.argv:
        mcp.run("streamable-http", host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", "8000")),
                stateless_http=True, json_response=True,
                # Public read-only data; the Host check would refuse the container's own name.
                transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))
    elif sys.argv[1:]:
        print(check_outages(*sys.argv[1:5]))
    else:
        mcp.run()


if __name__ == "__main__":
    main()
