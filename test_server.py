"""python -m unittest: invented notices in the suppliers' formats, no network."""
import json
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

from georgia_outages import server, sources
from georgia_outages.places import MAYBE, NO, YES, AddressError, Spot, find_address, spot_fits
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
            return server.check_outages(*address)

    def test_three_alphabets_give_one_answer(self):
        asked = (("Батуми", "Пушкина 141"), ("Batumi", "Pushkin St", "141"), ("ბათუმი", "პუშკინის 141"))
        heads, bodies = zip(*(self.ask(*a).split("\n", 1) for a in asked))
        self.assertEqual(len(set(bodies)), 1)
        self.assertIn("улица Александра Пушкина", heads[0])
        self.assertIn("Alexander Pushkin Street", heads[1])
        self.assertTrue(all(h.startswith("Batumi, ") for h in heads))
        answer = bodies[0]
        self.assertIn("emergency (SOCAR)", answer)
        self.assertIn("Power: no outages found", answer)
        self.assertIn("1152", answer)

    def test_another_house_or_a_past_outage_is_not_shown(self):
        self.assertIn("Gas: no outages found", self.ask("Батуми", "Пушкина 35"))

    def test_planned_power(self):
        self.assertIn("planned (Energo-Pro)", self.ask("Батуми", "Руставели 5"))

    def test_tbilisi(self):
        answer = self.ask("Тбилиси", "Костава 60")
        self.assertIn("emergency (Telasi)", answer)
        self.assertIn("emergency (GWP)", answer)
        self.assertIn("Water: no outages found", self.ask("Тбилиси", "Руставели 45"))

    def test_small_town_and_village(self):
        self.assertIn("emergency (UWSC)", self.ask("Боржоми", "Шанидзе 4"))
        self.assertIn("emergency (UWSC)", self.ask("Боржоми", "", "", "Ахалдаба"))
        self.assertIn("emergency (Energo-Pro)", self.ask("Гурджаани", "", "", "Ахашени"))

    def test_silent_supplier_is_not_good_news(self):
        def broken(url, *args, **kwargs):
            if "azure" in url:
                raise TimeoutError
            return fake(url)
        with patch.object(sources, "http", broken):
            answer = server.check_outages("Батуми", "Пушкина 141")
        self.assertIn("SOCAR does not answer", answer)
        self.assertNotIn("Gas: no outages found", answer)

    def test_unclear_addresses(self):
        self.assertIn("Several streets", self.ask("Батуми", "Химшиашвили 7"))
        self.assertIn("Unknown city", self.ask("Лондон", "Пушкина 1"))
        with self.assertRaises(AddressError):
            find_address("Батуми")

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
