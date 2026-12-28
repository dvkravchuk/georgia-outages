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
from .places import MAYBE, NO, WORD, YES, Spot, genitive, join_houses, kind_of, village_spot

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


# --- Batumi Status: water in Batumi ---------------------------------------------------

# Batumi Water has no list of its own. This Telegram channel passes on what the company and the local media announce,
# in one fixed format, and marks a post when the outage is over or called off.
BATUMI_STATUS = "https://t.me/s/batumi_status_ka?q=" + urllib.parse.quote("#წყალი")


def status_moment(text: str, day: float, last: bool = False) -> float | None:
    """"28.12, 14:00", "28.12" or "14:00". Without a date it is on the given day, without a time the day's start or end."""
    date, clock = re.search(r"(\d{1,2})\.(\d{1,2})(?!\d)", text), re.search(r"(\d{1,2}):(\d\d)", text)
    if not date and not clock:
        return None
    near = datetime.fromtimestamp(day, TBILISI_TIME)
    hour, minute = (int(clock[1]), int(clock[2])) if clock else (24 if last else 0, 0)
    if not date:
        moment = local(near.year, near.month, near.day, hour, minute)
        return moment + 24 * 3600 if last and moment <= day else moment
    years = (local(near.year + n, int(date[2]), int(date[1]), hour, minute) for n in (-1, 0, 1))
    return min((t for t in years if t), key=lambda t: abs(t - day), default=None)


def status_hours(text: str, posted: float) -> tuple[float, float | None]:
    before, dash, after = text.partition("–")
    if not dash and "მდე" in text:  # only "until"
        before, after = "", text
    start = status_moment(before, posted) or posted
    return start, status_moment(after, start, last=True)


def parse_batumi_status(page: str, city: str) -> list[Notice]:
    posts = page.split('class="tgme_widget_message_wrap')[1:]
    if not posts:  # the channel's description also has the hashtag, so there is always one
        raise ValueError("no posts")
    around = {city, "ხელვაჩაური"} if city == "ბათუმი" else {city}  # parts of Batumi are filed under Khelvachauri
    municipalities = {f"{genitive(c)} მუნიციპალიტეტი" for c in around}
    notices = []
    for post in posts:
        body = re.search(r'<div class="tgme_widget_message_text[^>]*>(.*?)</div>', post, flags=re.S)
        posted = when((re.search(r'<time[^>]* datetime="([^"]+)"', post) or ["", ""])[1])
        lines = [clean(line) for line in re.split(r"<br\s*/?>", body[1])] if body else []
        if not posted or not lines or not re.search("წყლის.*გათიშვა", lines[0]) or any(re.match("[✅❌]", line) for line in lines[1:3]):
            continue
        spots, whole, villages = [], NO, set()
        for part in (p for line in lines if line.startswith("📍") for p in line[1:].split(";")):
            place, _, listed = (p.strip() for p in part.partition(":"))
            if place.startswith("მთელი"):  # "the whole area: Batumi, the coast of Adjara and Ozurgeti"
                whole = YES
                continue
            if place == city and not listed:
                whole = max(whole, MAYBE)
            listed, more = re.subn(r"\s+და კიდევ \d+$", "", listed)
            for name in filter(None, join_houses(listed.split(","))):
                sure = "ნაწილობრივ" not in name
                name = re.sub(r"\s*\(ნაწილობრივ\)", "", name)
                if place in municipalities:
                    villages.add(name)
                    spots.append(Spot(village=name, sure=sure))
                elif place in villages:
                    spots.append(Spot(name, village=place, sure=sure))
                elif place == city:
                    spots.append(Spot(name, sure=sure))
                    words = WORD.findall(name)
                    street = any(kind_of(w) for w in words) or name.endswith("ს")
                    if not street or "მიმდებარე" in name:  # a district or "and the streets nearby": any address may be there
                        whole = max(whole, MAYBE)
            if more and place == city:
                whole = max(whole, MAYBE)
        if spots or whole:
            start, end = status_hours(next((line[1:] for line in lines if line.startswith("🕒")), ""), posted)
            text = " ".join(line[1:].strip() for line in lines if line.startswith("📍"))
            notices.append(Notice(spots, start, end, "გეგმიური" in lines[0], text, whole))
    return notices


def batumi_status(city: str) -> list[Notice]:
    return parse_batumi_status(http(BATUMI_STATUS, headers={"Accept": "text/html"}), city)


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
    missing: str = ""  # why finding nothing does not mean that there is no outage


BATUMI_WATER = ("Batumi Water publishes no list of outages. Batumi Status, a Telegram channel, passes on only those announced "
                "by the company or the media, so smaller ones may be missing. Batumi Water's hotline: 1152 or +995 422 24 22 22")


def services(city: str) -> list[Service]:
    if city == "თბილისი":
        return [Service("power", [("Telasi", telasi), ("Energo-Pro", energo)]),
                Service("gas", missing="Tbilisi Energy is not connected: see te.ge"),
                Service("water", [("GWP", gwp)])]
    water = Service("water", [("UWSC", uwsc)])
    if city in ("ბათუმი", "ხელვაჩაური"):
        water = Service("water", [("Batumi Status", batumi_status)], BATUMI_WATER)
    elif city in NOT_UWSC:
        water = Service("water", missing="The local water company is not connected")
    return [Service("power", [("Energo-Pro", energo)]), Service("gas", [("SOCAR", socar)]), water]
