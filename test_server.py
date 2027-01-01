"""python -m unittest: invented notices in the suppliers' formats, no network."""
import json
import os
import threading
import time
import unittest
import urllib.request
from base64 import b64decode
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from georgia_outages import apify, proxies, server, sources
from georgia_outages.places import MAYBE, NO, YES, Spot, find_address, spot_fits
from georgia_outages.sources import TBILISI_TIME

NOW = datetime.now(TBILISI_TIME)


def at(hours, style="%Y-%m-%d %H:%M:%S"):
    return (NOW + timedelta(hours=hours)).strftime(style)


ENERGO = {"status": 200, "data": [
    {"taskId": 1, "scName": "ბათუმი", "disconnectionArea": "ბათუმი/შოთა რუსთაველის ქ. №5, ბათუმი/გოგებაშვილის",
     "disconnectionDate": at(30), "reconnectionDate": at(33), "taskType": "1"},
    {"taskId": 2, "scName": "ქუთაისი", "disconnectionArea": "ქუთაისი/პუშკინის", "disconnectionDate": at(1),
     "reconnectionDate": at(2), "taskType": "2"},
    {"taskId": 3, "scName": "გურჯაანი", "disconnectionArea": "გურჯაანის რ-ნი/ახაშენი/უცნობი",
     "disconnectionDate": at(-1), "reconnectionDate": at(2), "taskType": "2"}]}
SOCAR = {"items": [
    {"id": "a", "title": "ბათუმი ალექსანდრე პუშკინის 141", "start": at(-1), "end": at(3), "type": "Unplanned"},
    {"id": "b", "title": "ბათუმი: პუშკინის ქუჩა", "start": at(-9), "end": at(-5), "type": "Planned"},
    {"id": "c", "title": "ჭიათურა ბათუმის ქუჩა", "start": at(1), "end": at(3), "type": "Planned"}]}
GWP = [{"type": "არაგეგმიური", "address": "", "emailText":
        f"დაზიანების გამო {at(-2, '%m/%d/%Y %H:%M')} დან {at(5, '%m/%d/%Y %H:%M')} საათამდე წყალმომარაგება შეუწყდება: "
        "შოთა რუსთაველის გამზირი N1-30, კოსტავას ქუჩა"}]
TELASI = {"api": {"list": [{"full_title": "არაგეგმური წყვეტა", "editor": "მერაბ კოსტავას ქ.,თამარ მეფის გამზ.",
                            "outage_time": at(-1), "poweron_time": at(1)}]}, "content": {"list": []}}
UWSC = {"items": [{"title": "ბორჯომი - წყალმომარაგების შეწყვეტა არაგეგმური სამუშაოების გამო",
                   "excerpt": f"შეწყვეტა: {at(-1)}; აღდგენა: {at(4)}; აბონენტები: 5; მისამართები: ბორჯომი აკ.შანიძის ქ.",
                   "address_list": ["ბორჯომი აკ.შანიძის ქ.", "ბორჯომი ს. ახალდაბა"]}]}


def status_post(head, state, where, hours, posted=-1):
    """As t.me/s shows a post."""
    lines = [f'<i class="emoji" style="background-image:url(\'//telegram.org/x.png\')"><b>💧</b></i> <b>{head}</b>', f"<b>{state}</b>", "",
             *(f'<i class="emoji"><b>📍</b></i> {place}' for place in where), f'<i class="emoji"><b>🕒</b></i> {hours}', "მიზეზი: ავარია", "",
             'წყარო: <a href="https://batumelebi.netgazeti.ge/news/1/">ბათუმელები</a>', '<a href="?q=%23">#<mark class="highlight">წყალი</mark></a> · #1']
    return ('<div class="tgme_widget_message_wrap js-widget_message_wrap"><div class="tgme_widget_message_text js-message_text" dir="auto">'
            + "<br/>".join(lines) + '</div><a class="tgme_widget_message_date"><time datetime="'
            + (datetime.now(timezone.utc) + timedelta(hours=posted)).isoformat(timespec="seconds") + '" class="time">09:22</time></a></div>')


ABOUT = status_post("Batumi Status — გათიშვები აჭარის სანაპიროზე", "ბათუმი, გონიო", [], "")
STATUS = ABOUT + status_post("წყლის ავარიული გათიშვა · ბათუმი", "🔴 მიმდინარეობს",
                             ["ბათუმი: ალექსანდრე პუშკინის ქუჩა, №141, 143; ხელვაჩაურის მუნიციპალიტეტი: წინსვლა, ორთაბათუმი"], at(3, "%d.%m, %H:%M-მდე"))


def fake(url, *_args, **_kwargs):
    for part, answer in (("energo", ENERGO), ("azure", SOCAR), ("ListPlan", []), ("gwp", GWP), ("telasi", TELASI), ("water.gov", UWSC), ("t.me", STATUS)):
        if part in url:
            return json.loads(json.dumps(answer))
    raise AssertionError(url)


class Outages(unittest.TestCase):
    def setUp(self):
        server.cache.clear()

    def ask(self, *address):
        with patch.object(sources, "http", fake):
            return json.loads(server.check_outages(*address))

    def test_three_alphabets_give_one_answer(self):
        ru, en, ka = (self.ask(*a) for a in
                      (("Батуми", "Пушкина 141"), ("Batumi", "Pushkin St", "141"), ("ბათუმი", "პუშკინის 141")))
        self.assertEqual([a["address"]["street"] for a in (ru, en, ka)],
                         ["улица Александра Пушкина", "Alexander Pushkin Street", "ალექსანდრე პუშკინის ქუჩა"])
        for answer in (ru, en, ka):
            del answer["address"]["street"]
        self.assertTrue(ru == en == ka)
        self.assertEqual(ru["address"], {"city": "Batumi", "house": "141", "street_ka": "ალექსანდრე პუშკინის ქუჩა"})
        self.assertEqual(ru["power"], {"status": "clear", "checked": ["Energo-Pro"]})
        cut, = ru["water"]["outages"]
        self.assertEqual((ru["water"]["status"], cut["type"], cut["source"], cut["match"], cut["end"]),
                         ("outage", "emergency", "Batumi Status", "exact", at(3, "%Y-%m-%dT%H:%M+04:00")))
        outage, = ru["gas"]["outages"]
        self.assertEqual((outage["type"], outage["source"], outage["match"]), ("emergency", "SOCAR", "exact"))
        self.assertEqual(datetime.fromisoformat(outage["end"]), (NOW + timedelta(hours=3)).replace(second=0, microsecond=0))

    def test_another_house_or_a_past_outage_is_not_shown(self):
        self.assertEqual(self.ask("Батуми", "Пушкина 35")["gas"]["status"], "clear")

    def test_planned_power(self):
        self.assertEqual(self.ask("Батуми", "Руставели 5")["power"]["outages"][0]["type"], "planned")

    def test_possible_match_quotes_the_notice(self):
        outage = self.ask("Батуми", "Руставели")["power"]["outages"][0]
        self.assertEqual(outage["match"], "possible")
        self.assertIn("რუსთაველის", outage["notice"])

    def test_tbilisi(self):
        answer = self.ask("Тбилиси", "Костава 60")
        self.assertEqual([answer[s]["status"] for s in ("power", "gas", "water")], ["outage", "unknown", "outage"])
        self.assertEqual(self.ask("Тбилиси", "Руставели 45")["water"]["status"], "clear")

    def test_small_town_and_village(self):
        answer = self.ask("Боржоми", "Шанидзе 4")
        self.assertEqual(answer["water"]["status"], "outage")
        self.assertIs(answer["address"]["street_in_directory"], False)
        self.assertEqual(self.ask("Боржоми", "", "", "Ахалдаба")["water"]["status"], "outage")
        self.assertEqual(self.ask("Гурджаани", "", "", "Ахашени")["power"]["status"], "outage")

    def test_silent_supplier_is_not_good_news(self):
        def broken(url, *args, **kwargs):
            if "azure" in url:
                raise TimeoutError
            return fake(url)
        with patch.object(sources, "http", broken):
            answer = json.loads(server.check_outages("Батуми", "Пушкина 141"))
        self.assertEqual(answer["gas"], {"status": "unknown", "failed": ["SOCAR"], "errors": {"SOCAR": "TimeoutError"}})
        self.assertEqual(answer["power"]["status"], "clear")

    def test_last_list_is_shown_with_its_time(self):
        def broken(*_args, **_kwargs):
            raise TimeoutError
        for age, statuses in ((3600, ["outage", "unknown"]), (server.STALE_SECONDS + 60, ["unknown", "unknown"])):
            server.cache.clear()
            self.ask("Батуми", "Руставели 5")
            for key, (read, notices) in list(server.cache.items()):
                server.cache[key] = (read - age, notices)
            with patch.object(sources, "http", broken):
                power = [json.loads(server.check_outages("Батуми", street))["power"] for street in ("Руставели 5", "Пушкина 141")]
            self.assertEqual([p["status"] for p in power], statuses)  # an old list never proves "clear"
            for p in power:
                self.assertEqual((p["failed"], "as_of" in p), (["Energo-Pro"], age == 3600))

    def test_batumi_water_finding_nothing_is_not_good_news(self):
        water = self.ask("Батуми", "Руставели 5")["water"]
        self.assertEqual((water["status"], water["checked"], "1152" in water["reason"]), ("unknown", ["Batumi Status"], True))
        for city in ("Батуми", "Хелвачаури"):
            self.assertEqual(self.ask(city, "", "", "Ортабатуми")["water"]["status"], "outage")
        with self.assertRaises(ValueError):  # the page has changed
            sources.parse_batumi_status("<html></html>", "ბათუმი")

    def test_batumi_status_posts(self):
        def fits(where, address=("Батуми", "Пушкина 141"), state="🔴 მიმდინარეობს", city="ბათუმი"):
            found = sources.parse_batumi_status(ABOUT + status_post("წყლის გათიშვა · ბათუმი", state, where, "დრო მითითებული არ არის"), city)
            return server.level(find_address(*address), found[0]) if found else NO
        for where, wanted in ((["ბათუმი: პუშკინის ქუჩა, ტაოს ქუჩა"], YES), (["ბათუმი: ტაოს ქუჩა"], NO), (["ბათუმი: გორგილაძის"], NO),
                              (["ბათუმი: ტაოს ქუჩა, ადლია"], MAYBE), (["ბათუმი: ტაოს ქუჩა მიმდებარე ქუჩებით"], MAYBE), (["ბათუმი"], MAYBE),
                              (["ბათუმი: ტაოს ქუჩა და კიდევ 23"], MAYBE), (["მთელი ზონა: ბათუმი, აჭარის სანაპირო და ოზურგეთი"], YES),
                              (["ხელვაჩაურის მუნიციპალიტეტი: მახო", "მახო: პუშკინის ქუჩა"], MAYBE), (["ქობულეთი: პუშკინის ქუჩა"], NO)):
            with self.subTest(where=where):
                self.assertEqual(fits(where), wanted)
        for state in ("✅ დასრულდა", "✅ სავარაუდოდ დასრულდა", "❌ გაუქმდა"):
            self.assertEqual(fits(["ბათუმი: პუშკინის ქუჩა"], state=state), NO)
        self.assertEqual(fits(["ბათუმი: ადლია"], ("Батуми", "", "", "Адлиа")), YES)

    def test_batumi_status_hours(self):
        def moment(*parts):
            return datetime(*parts, tzinfo=TBILISI_TIME).timestamp()
        posted = moment(2026, 12, 30, 13, 22)
        for text, start, end in (
            ("01.01, 00:00-მდე", posted, moment(2027, 1, 1)), ("18:00-მდე", posted, moment(2026, 12, 30, 18)),
            ("02:00-მდე", posted, moment(2026, 12, 31, 2)), ("დრო მითითებული არ არის", posted, None),
            ("31.12, 15:10–18:30", moment(2026, 12, 31, 15, 10), moment(2026, 12, 31, 18, 30)),
            ("31.12, 23:00–06:00", moment(2026, 12, 31, 23), moment(2027, 1, 1, 6)),
            ("30.12, 14:00 – ეტაპობრივი აღდგენა, სავარაუდოდ 01.01, 12:00", moment(2026, 12, 30, 14), moment(2027, 1, 1, 12)),
            ("30.12, 12:50 – სავარაუდოდ 16:03-მდე", moment(2026, 12, 30, 12, 50), moment(2026, 12, 30, 16, 3)),
            ("30.12, 11:22-დან, დასრულების დრო უცნობია", moment(2026, 12, 30, 11, 22), None),
            ("30.12, 21:00 – 02.01", moment(2026, 12, 30, 21), moment(2027, 1, 3))):
            with self.subTest(text=text):
                self.assertEqual(sources.status_hours(text, posted), (start, end))

    def test_energo_list_is_cut_at_100(self):
        def item(number, hours_ago, area, center):
            start = datetime.now(TBILISI_TIME) - timedelta(hours=hours_ago)
            return {"taskId": number, "taskType": "2", "disconnectionArea": area, "scName": center,
                    "disconnectionDate": f"{start:%Y-%m-%d %H:%M}", "reconnectionDate": f"{start + timedelta(hours=9):%Y-%m-%d %H:%M}"}
        far = [item(n, -20, "ზუგდიდი/გორკის", "ზუგდიდი") for n in range(100)]
        ours = [item(200, 2, "ბათუმი/პუშკინის ქ.", "ბათუმი")]
        old = [item(201, 90, "ბათუმი/გორგილაძის ქ.", "ბათუმი")]
        for own, nearby, wanted in ((ours, [], "outage"), (old, [], "clear"), ([], [], "unknown"),
                                    (old, TimeoutError(), "unknown"), (TimeoutError(), [], "unknown"), (old, far, "unknown")):
            def answer(url, body=None, *_args, **_kwargs):
                if "energo" not in url:
                    return fake(url)
                found = {"": far, "ბათუმი": own}.get(body["search"], nearby)
                if isinstance(found, Exception):
                    raise found
                return {"data": found}
            server.cache.clear()
            with patch.object(sources, "http", answer):
                power = json.loads(server.check_outages("Батуми", "Пушкина 141"))["power"]
            self.assertEqual((power["status"], "errors" in power), (wanted, wanted == "unknown"))
            self.assertEqual(any(name == "Energo-Pro" for name, _ in server.cache), wanted != "unknown")

    def test_socar_titles_with_a_region_or_the_word_city(self):
        for title, count in (("ქალაქი ბათუმი: პუშკინის ქ.", 1), ("აჭარა ბათუმი პუშკინის ქ.", 1), ("ქ. ბათუმი: პუშკინის ქ.", 1),
                             ("ოზურგეთი ბათუმის ქუჩა", 0)):
            notices = sources.parse_socar({"items": [{"title": title}]}, "ბათუმი")
            self.assertEqual([[s.street for s in n.spots] for n in notices], [["პუშკინის ქ"]] * count)

    def test_all_announced_days_and_all_socar_pages(self):
        def item(days):
            start = datetime.now(TBILISI_TIME) + timedelta(days=days)
            return {"title": "ბათუმი: პუშკინის ქ.", "type": "Planned", "start": start.isoformat(), "end": (start + timedelta(hours=5)).isoformat()}
        pages, read = [[item(d) for d in (9, 8, 7, 6)], [item(d) for d in (5, 4, 3)], [item(d) for d in (-8, -9)], [item(2)]], []
        broken = 0

        def answer(url, *_args, **_kwargs):
            if "azure" not in url:
                return fake(url)
            read.append(int(url.split("PageIndex=")[1].split("&")[0]))
            if read[-1] == broken:
                raise TimeoutError
            return {"items": pages[min(read[-1], len(pages)) - 1], "hasNext": True}
        with patch.object(sources, "http", answer):
            gas = json.loads(server.check_outages("Батуми", "Пушкина 141"))["gas"]
        self.assertEqual((gas["status"], len(gas["outages"]), read), ("outage", 7, [1, 2, 3]))  # stops at a page of old ones
        self.assertEqual([o["start"] for o in gas["outages"]], sorted(o["start"] for o in gas["outages"]))
        self.assertNotIn("more", gas)
        server.cache.clear()
        broken = 2  # what the first page told is kept
        with patch.object(sources, "http", answer):
            read.clear()
            gas = json.loads(server.check_outages("Батуми", "Пушкина 141"))["gas"]
        self.assertEqual((gas["status"], len(gas["outages"]), gas["failed"]), ("outage", 4, ["SOCAR"]))
        broken = 0
        pages[:], read[:] = [[item(1)]], []
        with patch.object(sources, "http", answer):
            gas = json.loads(server.check_outages("Батуми", "Руставели 5"))["gas"]
        self.assertEqual((gas["status"], len(read)), ("unknown", sources.SOCAR_PAGES))

    def test_unclear_addresses(self):
        answer = self.ask("Батуми", "Химшиашвили 7")
        self.assertEqual((answer["error"], len(answer["options"])), ("ambiguous_street", 2))
        self.assertEqual(self.ask("Лондон", "Пушкина 1")["error"], "unknown_city")
        self.assertEqual(self.ask("Батуми")["error"], "no_street")

    def test_matching(self):
        for city, street, text, wanted in (
            ("Батуми", "Пушкина 20", "პუშკინის N10-32", YES), ("Батуми", "Пушкина 81", "პუშკინის 79 | 81 | 81ა", YES),
            ("Батуми", "Мемеда Абашидзе 10", "ირაკლი აბაშიძის ქუჩა", NO), ("Батуми", "Мемеда Абашидзе 10", "აბაშიძის ქუჩა", MAYBE),
            ("Батуми", "Шерифа Химшиашвили 7", "ს. ხიმშიაშვილის 7", NO), ("Батуми", "Тамар Мепе 3", "ფარნავაზ მეფის 3", NO),
            ("Тбилиси", "проспект Агмашенебели 100", "დავით აღმაშენებლის გამზ.", YES),
            ("Кутаиси", "Акакия Церетели 170", "წერეთლის კენტი N165-193", NO), ("Самтредия", "Чавчавадзе 6", "ჭავჭავაძის ქ.№5", NO)):
            with self.subTest(street=street, text=text):
                self.assertEqual(spot_fits(find_address(city, street), Spot(text)), wanted)


class Proxies(unittest.TestCase):
    """Real requests through small proxies on this machine; the supplier's name is invented."""

    def setUp(self):
        proxies.last_good = None
        self.asked, self.authorizations = [], []
        for target in (patch.object(proxies, "PAUSE", 0.01), patch.object(proxies, "TOTAL_SECONDS", 3),
                       patch.object(proxies, "TRY_SECONDS", 0.5), patch.object(proxies, "STAGGER", 0.2),
                       patch.object(proxies, "DIRECT_STAGGER", 0.2)):
            target.start()
            self.addCleanup(target.stop)

    def proxy(self, name, *answers):
        """Gives the answers in turn, then the last one for ever: a status, or "hang" or "drip"."""
        left, asked, seen = list(answers), self.asked, self.authorizations

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                asked.append(name)
                seen.append(self.headers["Proxy-Authorization"])
                self.rfile.read(int(self.headers["Content-Length"]))
                answer = left.pop(0) if len(left) > 1 else left[0]
                if answer == "hang":
                    return time.sleep(1)
                body = b"<html>" if answer == "junk" else b'{"data": [1]}'
                self.send_response(answer if isinstance(answer, int) else 200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                try:
                    for byte in body:
                        self.wfile.write(bytes([byte]))
                        time.sleep(0.2 if answer == "drip" else 0)
                except OSError:
                    pass

            def log_message(self, *_args):
                pass

        web = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=web.serve_forever, daemon=True).start()
        self.addCleanup(web.server_close)
        self.addCleanup(web.shutdown)
        return f"127.0.0.1:{web.server_port}"

    def get(self, *addresses):
        with patch.dict(os.environ, {"GEORGIA_PROXIES": ", ".join(addresses), "no_proxy": "", "NO_PROXY": ""}):
            return proxies.fetch(urllib.request.Request("http://supplier.test/", data=b"{}"))

    def test_dead_ones_are_passed_over_and_the_good_one_is_remembered(self):
        addresses = ("127.0.0.1:1", self.proxy("hang", "hang"), self.proxy("drip", "drip"), self.proxy("junk", "junk"),
                     self.proxy("refuses", 403), self.proxy("good", 200))
        self.assertEqual(self.get(*addresses), {"data": [1]})
        self.assertEqual(self.asked, ["hang", "drip", "junk", "refuses", "good"])
        self.get(*addresses)
        self.assertEqual(self.asked[5:], ["good"])

    def test_a_silent_one_does_not_hold_up_the_next(self):
        started = time.monotonic()
        with patch.object(proxies, "TRY_SECONDS", 2):
            self.assertEqual(self.get(self.proxy("a", "hang"), self.proxy("b", "hang"), self.proxy("c", 200)), {"data": [1]})
        self.assertLess(time.monotonic() - started, 0.9)

    def test_user_name_with_a_comma(self):
        """Apify takes the country in the user name, see .actor/start.sh."""
        self.get("http://groups-RESIDENTIAL%2Ccountry-GE:secret@" + self.proxy("a", 200))
        self.assertEqual(b64decode(self.authorizations[0].split()[1]), b"groups-RESIDENTIAL,country-GE:secret")

    def test_404_is_tried_again(self):
        self.assertEqual(self.get(self.proxy("a", 404, 404, 200), self.proxy("b", 200)), {"data": [1]})
        self.assertEqual(self.asked, ["a", "a", "a"])

    def test_404_moves_on_and_comes_back(self):
        self.assertEqual(self.get(self.proxy("a", 404, 404, 404, 200), self.proxy("b", 403)), {"data": [1]})
        self.assertEqual(self.asked, ["a", "a", "a", "b", "a"])

    def test_gives_up_in_time_and_tells_no_secrets(self):
        started = time.monotonic()
        with self.assertRaises(proxies.NoAnswer) as caught:
            self.get("http://me:secret@" + self.proxy("a", "hang"), self.proxy("b", 404))
        self.assertLess(time.monotonic() - started, 4)
        self.assertNotIn("secret", str(caught.exception))
        self.assertNotIn("127.0.0.1", str(caught.exception))
        self.assertIn("HTTP 404", str(caught.exception))

    def direct(self, *answers):
        with patch.dict(os.environ, {"no_proxy": "*", "GEORGIA_PROXIES": "127.0.0.1:1"}):
            return sources.http(f"http://{self.proxy('site', *answers)}/", {})

    def test_other_suppliers_are_tried_again_too(self):
        for answers in ((500, 200), (404, 503, 200), ("junk", 200), ("hang", 200)):
            self.asked.clear()
            proxies.last_good = "http://kept:1"
            self.assertEqual(self.direct(*answers), {"data": [1]})
            self.assertEqual(len(self.asked), len(answers))
            self.assertEqual(proxies.last_good, "http://kept:1")

    def test_other_suppliers_are_not_asked_for_ever(self):
        with self.assertRaises(proxies.NoAnswer) as caught:
            self.direct(500)
        self.assertEqual(len(self.asked), proxies.DIRECT_TRIES)
        self.assertIn("HTTP 500", str(caught.exception))

    def test_setting(self):
        for text, wanted in (("", [None]), (" 1.2.3.4:80\nhttp://u:p@h:1, direct 1.2.3.4:80", ["http://1.2.3.4:80", "http://u:p@h:1", "direct"])):
            with patch.dict(os.environ, {"GEORGIA_PROXIES": text}):
                self.assertEqual(proxies.routes(), wanted)
        with patch.dict(os.environ, {"GEORGIA_PROXIES": "socks5://1.2.3.4:1080"}), self.assertRaises(ValueError):
            proxies.routes()


class Charging(unittest.TestCase):
    def calls(self, answer, **environment):
        asked = []
        with patch.dict(os.environ, environment), patch.object(server, "report", return_value=answer), \
                patch.object(apify.urllib.request, "urlopen", side_effect=lambda request, **_: asked.append(request) or open(os.devnull)):
            server.check_outages("Batumi", "Pushkin")
        return asked

    def test_only_answers_on_apify_are_charged(self):
        run = {"ACTOR_RUN_ID": "run1", "APIFY_TOKEN": "token"}
        good, bad = {"address": {}, "power": {"checked": ["Energo-Pro"]}}, {"address": {}, "power": {"failed": ["Energo-Pro"]}}
        self.assertEqual(self.calls(good), [])
        self.assertEqual(self.calls(bad, **run), [])
        request, = self.calls(good, **run)
        self.assertEqual(request.full_url, "https://api.apify.com/v2/actor-runs/run1/charge")
        self.assertEqual(json.loads(request.data), {"eventName": "outage-check", "count": 1})

    def test_a_failed_charge_does_not_lose_the_answer(self):
        with patch.dict(os.environ, {"ACTOR_RUN_ID": "run1", "APIFY_TOKEN": "token"}), \
                patch.object(server, "report", return_value={"power": {"checked": ["Energo-Pro"]}}), \
                patch.object(apify.urllib.request, "urlopen", side_effect=OSError("no")):
            self.assertIn("Energo-Pro", server.check_outages("Batumi", "Pushkin"))


if __name__ == "__main__":
    unittest.main()