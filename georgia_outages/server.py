"""MCP server: planned and current power, gas and water outages for an address in Georgia."""
from __future__ import annotations

import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

from mcp.server import MCPServer
from mcp.server.transport_security import TransportSecuritySettings

from . import sources
from .places import MAYBE, NO, YES, Address, AddressError, find_address, spot_fits, street_fits
from .sources import TBILISI_TIME, Notice

CACHE_SECONDS = 300
ONGOING_HOURS = 24  # how long a notice without an end time is believed
MAX_ROWS = 5

cache: dict[tuple[str, str], tuple[float, list[Notice]]] = {}
locks: dict[tuple[str, str], threading.Lock] = {}
pool = ThreadPoolExecutor(max_workers=8)
mcp = MCPServer("georgia-outages")


def load(name: str, fetch, city: str) -> list[Notice] | None:
    """The supplier's notices, at most five minutes old. None when it does not answer."""
    key = (name, city)
    with locks.setdefault(key, threading.Lock()):
        if key in cache and time.time() - cache[key][0] < CACHE_SECONDS:
            return cache[key][1]
        try:
            notices = fetch(city)
        except Exception as problem:  # a supplier may fail in any way; the others must go on
            print(f"{name}: {type(problem).__name__}: {problem}", file=sys.stderr, flush=True)
            return None
        cache[key] = (time.time(), notices)
        return notices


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


def span(notice: Notice) -> str:
    start = datetime.fromtimestamp(notice.start, TBILISI_TIME) if notice.start else None
    end = datetime.fromtimestamp(notice.end, TBILISI_TIME) if notice.end else None
    if not start:
        return f"до {end:%d.%m %H:%M}"
    if not end:
        return f"с {start:%d.%m %H:%M}, окончание не указано"
    return f"{start:%d.%m %H:%M}–{end:%H:%M}" if start.date() == end.date() else f"{start:%d.%m %H:%M} – {end:%d.%m %H:%M}"


def report(address: Address) -> str:
    lines, now = [address.label], time.time()
    if address.street and not address.street.listed and not address.village:
        lines.append("Улицы нет в справочнике, сравниваю по звучанию")
    wanted = sources.services(address.city)
    answers = {name: pool.submit(load, name, fetch, address.city) for s in wanted for name, fetch in s.sources}
    for service in wanted:
        if service.missing:
            lines.append(f"{service.name}: нет данных, {service.missing}")
            continue
        rows, silent = [], []
        for name, _ in service.sources:
            notices = answers[name].result()
            if notices is None:
                silent.append(name)
                continue
            for notice in notices:
                if is_coming(notice, now) and (sure := level(address, notice)):
                    rows.append((-sure, notice.start or 0, notice, name))
        rows.sort(key=lambda r: r[:2])
        for minus, _, notice, name in rows[:MAX_ROWS]:
            kind = "плановое" if notice.planned else "авария"
            doubt = "" if -minus == YES else f"; совпадение неточное: {notice.text[:160]}"
            lines.append(f"{service.name}: {span(notice)}, {kind} ({name}){doubt}")
        if len(rows) > MAX_ROWS:
            lines.append(f"{service.name}: и ещё {len(rows) - MAX_ROWS}")
        if silent:
            lines.append(f"{service.name}: {', '.join(silent)} не отвечает, отключения возможны")
        elif not rows:
            lines.append(f"{service.name}: отключений не найдено ({', '.join(n for n, _ in service.sources)})")
    return "\n".join(lines)


@mcp.tool(structured_output=False)
def check_outages(city: str, street: str = "", house: str = "", village: str = "") -> str:
    """Current and announced power, gas and water outages for an address in Georgia (the country).
    Names in Russian, English or Georgian. For a village, city is its municipality centre and village is its name.
    Times are Georgian. "Совпадение неточное" is a possible match: judge it by the quoted notice."""
    try:
        return report(find_address(city, street, house, village))
    except AddressError as problem:
        return str(problem)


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
