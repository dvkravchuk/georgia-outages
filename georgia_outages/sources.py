"""The suppliers' own outage lists, read as they are published on their sites."""
from __future__ import annotations

import html
import json
import re
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from . import proxies
from .places import MAYBE, NO, YES, Spot, genitive, join_houses, village_spot

TBILISI_TIME = timezone(timedelta(hours=4))
MONTHS = "იანვ თებე მარტ აპრი მაის ივნი ივლი აგვი სექტ ოქტო ნოემ დეკე".split()


@dataclass
class Notice:
    spots: list[Spot]
    start: float | None
    end: float | None
    planned: bool
    text: str  # Georgian, for the reader to judge a doubtful match
    whole: int = NO  # does it cover the whole city?
    note: str = ""  # longer wording that may name streets the title does not


class Partial(list):
    """Notices from a list that may lack some."""

    def __init__(self, notices: list[Notice], why: str):
        super().__init__(notices)
        self.why = why


def http(url: str, body: dict | None = None, headers: dict | None = None, georgian: bool = False, until: float | None = None):
    """Every request is tried again if it fails. georgian: the site answers only to Georgia, so go through GEORGIA_PROXIES."""
    request = urllib.request.Request(
        url, data=json.dumps(body).encode() if body is not None else None,
        headers={"User-Agent": "georgia-outages-mcp/1.0", "Accept": "application/json",
                 "Content-Type": "application/json; charset=UTF-8", **(headers or {})})
    return proxies.fetch(request, until, georgian)


def clean(markup: str) -> str:
    markup = re.sub(r"</?(?:p|br|div|li|h\d)\b[^>]*>", " ", markup or "", flags=re.I)
    return " ".join(html.unescape(re.sub(r"<[^>]*>", "", markup)).split())  # <span> may cut a word in two


def when(text: str | None) -> float | None:
    """ISO time to an epoch. A time without an offset is Georgian time."""
    found = re.match(r"(\d{4}-\d\d-\d\d)[T ](\d{1,2}):(\d\d)(?::\d\d(?:\.\d+)?)?(Z|[+-]\d\d:\d\d)?", text or "")
    if not found or found[1].startswith("0001"):
        return None
    offset = (found[4] or "+04:00").replace("Z", "+00:00")
    return datetime.fromisoformat(f"{found[1]}T{int(found[2]):02}:{found[3]}:00{offset}").timestamp()


def local(year: int, month: int, day: int, hour: int = 0, minute: int = 0) -> float | None:
    try:
        return (datetime(year, month, day, tzinfo=TBILISI_TIME) + timedelta(hours=hour, minutes=minute)).timestamp()
    except ValueError:
        return None


def named(city: str, text: str) -> bool:
    """Is the city itself named, and not a street called after it?"""
    return bool(re.search(rf"(?<![ა-ჿ]){city}(?![ა-ჿ])", text))


# --- Energo-Pro: power outside Tbilisi --------------------------------------------

def parse_energo(data: dict, city: str) -> list[Notice]:
    notices = []
    for a in data["data"]:
        area, center = a.get("disconnectionArea") or "", a.get("scName") or ""
        here, spots, whole = named(city, center), [], NO
        for part in join_houses(re.split("[,;]", area)):
            # "city/street", "city/city/street", "district/village/street"
            steps = [s.strip() for s in part.split("/") if s.strip() not in ("", "0", "უცნობი")]
            if not steps:
                continue
            district = re.search("რ-ნი|რაიონი", steps[0])
            ours = named(city, steps[0]) or (bool(district) and genitive(city) in steps[0])
            if len(steps) == 1:
                if here and not ours:
                    village = re.match(r"(?:სოფ(?:ელი)?|ს)\.?\s*([ა-ჿ]+)", steps[0])
                    spots.append(Spot(village=village[1]) if village else Spot(steps[0]))
            elif ours or here:
                town = [s for s in steps[1:-1] if s != city]
                if ours and set(steps[1:]) == {city}:
                    whole = MAYBE  # some customers there have no street on file
                elif district and len(steps) == 2:
                    spots.append(Spot(village=steps[1]))
                elif town or not ours or steps[0].startswith("სოფ"):
                    spots.append(Spot(steps[-1], village=town[0] if town else steps[0]))
                else:
                    spots.append(Spot(steps[-1]))
            elif city == "ბათუმი" and "ხელვაჩაურ" in steps[0]:
                # Parts of Batumi are still filed under the Khelvachauri district.
                spots.append(Spot(steps[-1], sure=False))
        if spots or whole or (named(city, area) and here):
            notices.append(Notice(spots, when(a.get("disconnectionDate")), when(a.get("reconnectionDate")),
                                  str(a.get("taskType")) == "1", area, NO if spots else MAYBE))  # with streets named, trust them
    return notices


ENERGO_LIMIT = 100  # the most it lists for one search, the latest start first; there are no further pages
ENERGO_HOURS = 24  # no outage in its lists lasts this long, so a list that goes back this far holds all that go on now
ENERGO_NEARBY = {"ბათუმი": ["ხელვაჩაურ"]}  # service centres that also file parts of the city


def energo(city: str) -> list[Notice]:
    until = proxies.deadline()  # one for all requests

    def ask(text: str) -> list[dict] | Exception:
        try:
            return http("https://my.energo-pro.ge/owback/searchAlerts", {"search": text}, georgian=True, until=until).get("data") or []
        except Exception as problem:
            return problem

    def reaches_back(found: list[dict] | Exception) -> bool:
        if isinstance(found, Exception) or not found:
            return False
        starts = [when(a.get("disconnectionDate")) or time.time() for a in found]
        return len(found) < ENERGO_LIMIT or min(starts) < time.time() - ENERGO_HOURS * 3600

    # The search goes by the service centre. Not every town has its own, so the list for all of them is read too.
    with ThreadPoolExecutor(max_workers=4) as pool:
        everything, own, *nearby = answers = list(pool.map(ask, ["", city, *ENERGO_NEARBY.get(city, [])]))
    failures = [a for a in answers if isinstance(a, Exception)]
    lists = [a for a in answers if not isinstance(a, Exception)]
    if not any(lists):  # it covers most of the country, so an empty list is a fault
        raise failures[0] if failures else ValueError("empty list")
    different = {json.dumps(a, sort_keys=True): a for found in lists for a in found}
    notices = parse_energo({"data": list(different.values())}, city)
    if reaches_back(everything) or (reaches_back(own) and all(found == [] or reaches_back(found) for found in nearby)):
        return notices
    return Partial(notices, str(failures[0]) if failures else f"only its latest {ENERGO_LIMIT} notices could be read")


# --- SOCAR: gas outside Tbilisi -----------------------------------------------------

def parse_socar(data: dict, city: str) -> list[Notice]:
    notices = []
    for g in data["items"]:
        title = " ".join((g.get("title") or "").split())
        note = (g.get("detail") or {}).get("notificationDescription") or g.get("description") or ""
        head = re.match(rf"(?:აჭარა[\s,]+)?(?:ქალაქი\s+|ქ\.\s*)?(?:{city}(?:\s+მუნიციპალიტეტი)?|{genitive(city)}\s+მუნიციპალიტეტი)(?![ა-ჿ])\s*[:;.,\-–]?\s*", title)
        if g.get("isDeactivated") or not (head or re.search(rf"(?<![ა-ჿ]){genitive(city)} მუნიციპალიტეტ", note)):
            continue
        rest = (title[head.end():] if head else title).strip(" .")
        whole = not rest or rest in ("სრულად", "მთლიანად")
        spots = []
        for part in join_houses(re.split("[,;]", re.sub(r"^სოფლები\s*[-–:]\s*", "სოფ. ", rest))):
            village = re.match(r"(?:სოფ(?:ელი|\.)|დაბა)\s*(.+)", part)
            spots.append(village_spot(village[1]) if village else Spot(part))
        notices.append(Notice([] if whole else spots, when(g.get("start")), when(g.get("end")),
                              g.get("type") == "Planned", title, YES if whole else NO, note))
    return notices


SOCAR_DAYS = 3  # it lists the latest first, only roughly in order, so read well past today
SOCAR_PAGES = 10


def socar(city: str) -> list[Notice]:
    until, notices = proxies.deadline(), []
    for page in range(1, SOCAR_PAGES + 1):  # 15 to a page, whatever PageSize says
        query = urllib.parse.urlencode({"PageIndex": page, "PageSize": 100, "searchText": city})
        try:
            data = http(f"https://utilixwebapi.azurewebsites.net/api/Outage/GetOutagesWithPaging?{query}",
                        headers={"Origin": "https://mygas.ge", "Referer": "https://mygas.ge/"}, until=until)
        except Exception as problem:
            if page == 1:
                raise
            return Partial(notices, f"page {page}: {problem}")
        notices += parse_socar(data, city)
        starts = [when(g.get("start")) or 0 for g in data["items"]]
        if not data.get("hasNext") or not starts or min(starts) < time.time() - SOCAR_DAYS * 24 * 3600:
            return notices
    return Partial(notices, f"only its latest {SOCAR_PAGES} pages were read")


# --- UWSC: water outside Tbilisi and Adjara -------------------------------------------

def parse_uwsc(data: dict, city: str) -> list[Notice]:
    notices = []
    for w in data["items"]:
        title = w.get("title") or ""
        if not named(city, title.split(" - ")[0]):
            continue
        about = w.get("excerpt") or clean(w.get("content") or "")
        times = {k: when(v.strip()) for k, v in re.findall(r"(შეწყვეტა|აღდგენა):\s*([\d\- :]+)", about)}
        spots, whole = [], NO
        for address in join_houses(w.get("address_list") or []):
            rest = re.sub(rf"^(?:ქ\.\s*)?{city}(?![ა-ჿ])\s*", "", address).strip()
            village = re.match(r"(?:ს\.|სოფ\.|სოფელი|დაბა)\s*([ა-ჿ]{3,}[იაეოუ](?![ა-ჿ]).*)", rest)
            if not rest:
                whole = MAYBE
            else:
                spots.append(village_spot(village[1]) if village else Spot(rest))
        notices.append(Notice(spots, times.get("შეწყვეტა") or when(w.get("published_at")),
                              times.get("აღდგენა") or when(w.get("end_date")), "არაგეგმ" not in title,
                              ", ".join(w.get("address_list") or []) or title, whole))
    return notices


def uwsc(city: str) -> list[Notice]:
    # Works may be announced days ahead or run for days; the unfiltered list is a megabyte.
    since = datetime.now(TBILISI_TIME) - timedelta(days=5)
    data = http(f"https://water.gov.ge/api/v1/site/planned-works?date_from={since:%Y-%m-%d}&page=1&page_size=100")
    return parse_uwsc(data, city)


# --- GWP: water in Tbilisi ---------------------------------------------------------------

def gwp_time(a: int, b: int, year: int, hour: int, minute: int, now: float) -> float | None:
    """Typed by hand, mostly month first but not always: the reading nearer to today is right."""
    readings = [t for t in (local(year, a, b, hour, minute), local(year, b, a, hour, minute)) if t]
    return min(readings, key=lambda t: abs(t - now), default=None)


def parse_gwp(items: list[dict], now: float) -> list[Notice]:
    notices = []
    for item in items:
        text = " ".join((item.get("emailText") or item.get("smsText") or item.get("address") or "").split())
        start = end = None
        for a, b, y, h, m, after in re.findall(r"(\d{1,2})/(\d{1,2})/(\d{4})\s+(\d{1,2}):(\d\d)\s*(\S*)", text):
            moment = gwp_time(int(a), int(b), int(y), int(h), int(m), now)
            if "მდე" in after:
                end = moment
            elif start is None:
                start = moment
        listed = re.search(r":(?!\d\d)([^:]*)$", text)  # after the last colon that is not in a time
        places = listed[1] if listed else item.get("address") or ""
        parts = re.split(r"[,;]|\sდა\s(?![NN№]?\s*\d)", places)
        notices.append(Notice([Spot(p) for p in join_houses(parts)], start, end,
                              "არაგეგმ" not in (item.get("type") or ""), text, note=item.get("address") or ""))
    return notices


def gwp(_city: str) -> list[Notice]:
    until = proxies.deadline()  # one for both requests
    both = [http(f"https://www.gwp.ge/api/{path}", georgian=True, until=until) for path in ("Disconnect", "Disconnect/ListPlanAsync")]
    return [n for items in both for n in parse_gwp(items, time.time())]


# --- Telasi: power in Tbilisi ----------------------------------------------------------------

def telasi_spots(text: str) -> list[Spot]:
    spots = []
    for part in join_houses(re.split(r"[,;]|\sდა\s", text)):
        village = re.match(r"\(([^)]*)\)\s*(.+)", part)  # "(სოფ.ახალდაბა)ბეთანიის ქ."
        spots.append(Spot(village[2], village=village[1]) if village else Spot(part))
    return spots


def parse_telasi(data: dict) -> list[Notice]:
    if "api" not in data and "content" not in data:
        raise ValueError("unexpected answer")
    notices = []
    for item in (data.get("api") or {}).get("list") or []:
        text, title = clean(item.get("editor")), clean(item.get("full_title") or item.get("title"))
        notices.append(Notice(telasi_spots(text), when(item.get("outage_time")), when(item.get("poweron_time")),
                              "გეგმ" in title and "არაგეგმ" not in title, text or title))
    for item in (data.get("content") or {}).get("list") or []:
        title, posted = clean(item.get("title")), when(item.get("created_at"))
        listed = r"(?:ქუჩებს|შეეხება|ტერიტორიას)\s*:\s*(.*?)(?:\.\s*(?:ელექტრო|აღდგენ)|ქუჩების\s|მოსახლეობას|აღდგენის|$)"
        if "არაგეგმ" in title:  # an accident, published once the lights are already off
            text = clean(item.get("editor"))
            eta = re.search(r"აღდგენის[^:]*:\s*(\d{1,2})\s*\.\s*(\d{1,2})\s*\.\s*(\d{4})\s*(\d{1,2})\s*:\s*(\d\d)", text)
            end = local(int(eta[3]), int(eta[2]), int(eta[1]), int(eta[4]), int(eta[5])) if eta else None
            streets = re.search(listed, text)
            notices.append(Notice(telasi_spots(streets[1]) if streets else [], None if end else posted, end, False, text,
                                  NO if streets else MAYBE))
            continue
        # Planned works: one notice, a paragraph with its own hours for every district.
        date = re.search(r"(\d{1,2})\s+([ა-ჿ]{4})", title)
        if not posted or not date or date[2] not in MONTHS:
            continue
        month, year = MONTHS.index(date[2]) + 1, datetime.fromtimestamp(posted, TBILISI_TIME)
        year = year.year + (1 if month < year.month - 6 else 0)
        for paragraph in re.split(r"</p>", item.get("editor") or "", flags=re.I):
            text = clean(paragraph)
            streets = re.search(listed, text)
            hours = re.search(r"(\d{1,2})\s*:\s*(\d\d)\s*საათიდან\s*(\d{1,2})\s*:\s*(\d\d)\s*საათამდე", text)
            if not streets:
                continue
            start, end = local(year, month, int(date[1])), local(year, month, int(date[1]), 24)
            if hours:
                h = [int(x) for x in hours.groups()]
                start = local(year, month, int(date[1]), h[0], h[1])
                end = local(year, month, int(date[1]), h[2] + (24 if (h[2], h[3]) <= (h[0], h[1]) else 0), h[3])
            notices.append(Notice(telasi_spots(streets[1]), start, end, True, text))
    return notices


def telasi(_city: str) -> list[Notice]:
    return parse_telasi(http("https://app.telasi.ge/api/view/telasi/getPoweroutages",
                             {"contentType": "poweroutage", "searchText": "", "perPage": 100}, {"lang": "ka"}))


# --- Who serves whom -----------------------------------------------------------------------------

ADJARA = {"ბათუმი", "ქობულეთი", "ხელვაჩაური", "ქედა", "შუახევი", "ხულო"}
NOT_UWSC = ADJARA | {"მცხეთა", "რუსთავი", "გარდაბანი"}


@dataclass
class Service:
    name: str
    sources: list[tuple[str, object]] = field(default_factory=list)
    missing: str = ""


def services(city: str) -> list[Service]:
    if city == "თბილისი":
        return [Service("power", [("Telasi", telasi), ("Energo-Pro", energo)]),
                Service("gas", missing="Tbilisi Energy is not connected: see te.ge"),
                Service("water", [("GWP", gwp)])]
    water = Service("water", [("UWSC", uwsc)])
    if city == "ბათუმი":
        water = Service("water", missing="Batumis Tskali is not connected: hotline 1152")
    elif city in NOT_UWSC:
        water = Service("water", missing="The local water company is not connected")
    return [Service("power", [("Energo-Pro", energo)]), Service("gas", [("SOCAR", socar)]), water]
