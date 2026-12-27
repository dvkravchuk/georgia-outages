"""python -m unittest: invented notices in the suppliers' formats, no network."""
import json
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

from georgia_outages import server, sources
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


def fake(url, *_args, **_kwargs):
    for part, answer in (("energo", ENERGO), ("azure", SOCAR), ("ListPlan", []), ("gwp", GWP), ("telasi", TELASI), ("water.gov", UWSC)):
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
        self.assertEqual(ru["water"]["status"], "unknown")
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
        self.assertEqual(answer["gas"], {"status": "unknown", "failed": ["SOCAR"]})
        self.assertEqual(answer["power"]["status"], "clear")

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


if __name__ == "__main__":
    unittest.main()
