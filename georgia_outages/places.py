"""Addresses in Georgia: understands them in Russian, English or Georgian and finds
them in the Georgian text of an outage notice."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, replace
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path

# How sure we are that a notice is about the address.
NO, MAYBE, YES = 0, 1, 2

# Municipalities as the suppliers write them.
CITIES = """თბილისი ბათუმი ქუთაისი რუსთავი გორი ზუგდიდი ფოთი ქობულეთი ხაშური სამტრედია სენაკი
ზესტაფონი მარნეული თელავი ახალციხე ოზურგეთი კასპი ჭიათურა გარდაბანი ბორჯომი საგარეჯო მცხეთა
გურჯაანი ყვარელი სიღნაღი ახმეტა ლაგოდეხი დუშეთი წყალტუბო ტყიბული ახალქალაქი ნინოწმინდა წალკა
თეთრიწყარო ბოლნისი დმანისი ხობი მესტია ამბროლაური ონი ლანჩხუთი ხონი ხელვაჩაური ქედა შუახევი
ხულო ჩოხატაური ბაღდათი ვანი თერჯოლა საჩხერე ხარაგაული დედოფლისწყარო თიანეთი ყაზბეგი ლენტეხი
ცაგერი აბაშა მარტვილი ჩხოროწყუ წალენჯიხა ადიგენი ასპინძა ქარელი""".split()
CITY_ALIASES = {
    "сигнахи": "სიღნაღი", "сигнаги": "სიღნაღი", "цхалтубо": "წყალტუბო", "tskhaltubo": "წყალტუბო",
    "степанцминда": "ყაზბეგი", "stepantsminda": "ყაზბეგი", "სტეფანწმინდა": "ყაზბეგი",
    "дедоплисцкаро": "დედოფლისწყარო", "тетрицкаро": "თეთრიწყარო", "тифлис": "თბილისი",
}

STREET, LANE, DEAD_END = "street", "lane", "dead end"
KINDS = {
    STREET: ("ქუჩ", "გამზ", "გზატკ", "მოედ", "улиц", "просп", "шосс", "площ", "stre", "aven", "high", "squa"),
    LANE: ("შეს", "გასასვ", "переу", "проез", "lane"),
    DEAD_END: ("ჩიხ", "тупик", "dead", "end"),
}
FULL_KINDS = {"ave": "aven", "пр": "прос", "ул": "улиц", "st": "stre", "str": "stre"}
SHORT_KINDS = {"ქ": STREET, "ул": STREET, "пр": STREET, "ave": STREET, "st": STREET, "str": STREET, "пер": LANE}
NOISE = {"и", "და", "დან", "მდე", "სოფ", "სოფელი", "დაბა", "ქალაქი", "дом", "д", "г", "ნომერი", "no", "the"}
ROMAN = {"i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5, "vi": 6, "vii": 7, "viii": 8, "ix": 9, "x": 10}
TITLES = {"მეფ"}  # "king" is not a surname: თამარ მეფის and ფარნავაზ მეფის are two streets
WORD = re.compile(r"[ა-ჿ]+|[а-яёіїєґ]+|[a-z]+")

GEORGIAN = dict(zip("აბგდევზთიკლმნოპჟრსტუფქღყშჩცძწჭხჯჰ",
                    ["a", "b", "g", "d", "e", "v", "z", "t", "i", "k", "l", "m", "n", "o", "p", "j", "r", "s", "t",
                     "u", "p", "k", "g", "k", "w", "q", "c", "dz", "c", "q", "h", "j", "h"]))
RUSSIAN = {**dict(zip("абвгдеёжзийклмнопрстуфхцчшщъыьэюяіїєґ",
                      ["a", "b", "v", "g", "d", "e", "e", "j", "z", "i", "i", "k", "l", "m", "n", "o", "p", "r", "s",
                       "t", "u", "p", "h", "c", "q", "w", "w", "", "i", "", "e", "iu", "ia", "i", "i", "ie", "g"]))}


class AddressError(ValueError):
    """An address that cannot be looked up: a code for the agent, a hint, and choices if there are any."""

    def __init__(self, code: str, hint: str, options: list[str] | None = None):
        super().__init__(hint)
        self.answer = {"error": code, "hint": hint, **({"options": options} if options else {})}


def ratio(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b, autojunk=False).ratio()


def stem(word: str) -> str:
    """Drops the Georgian genitive or nominative ending: პუშკინის -> პუშკინ."""
    for end in ("ისა", "ის", "ს", "ი"):
        if word.endswith(end) and len(word) - len(end) >= 3:
            word = word[: -len(end)]
            break
    return word[:-1] if len(word) > 3 and word[-1] in "აე" else word


@lru_cache(maxsize=60000)
def sound(word: str) -> str:
    """One spelling for three alphabets: Пушкина, Pushkin and პუშკინის are all "puwkin"."""
    word = word.lower()
    if re.match("[ა-ჿ]", word):
        out = "".join(GEORGIAN.get(c, "") for c in stem(word))
    elif re.match("[а-яёіїєґ]", word):
        out = "".join(RUSSIAN.get(c, "") for c in re.sub("(ого|его)$", "", word.replace("дж", "ж")))
    else:
        out = word
        for old, new in (("dzh", "j"), ("zh", "j"), ("sh", "w"), ("ch", "q"), ("ts", "c"), ("kh", "h"), ("gh", "g"),
                         ("ph", "p"), ("th", "t"), ("x", "h"), ("y", "i"), ("f", "p")):
            out = out.replace(old, new)
    return out.rstrip("aeiou") or out


def alike(a: str, b: str) -> bool:
    """Equal, or one small typo apart in a long word."""
    return a == b or (min(len(a), len(b)) >= 6 and ratio(a, b) >= 0.9)


@lru_cache(maxsize=20000)
def kind_of(word: str) -> str | None:
    if word in SHORT_KINDS:
        return SHORT_KINDS[word]
    return next((k for k, starts in KINDS.items() if any(word.startswith(s) for s in starts)), None)


def side_kind(words: list[str]) -> str:
    """A lane or a dead end of a street, or the street itself. "ქუჩა შესახვევებით" is a street *with* its lanes."""
    return next((k for w in words if (k := kind_of(w)) and k != STREET and not w.endswith("ებით")), STREET)


def ordinal(text: str) -> int | None:
    """The number of a lane: "II შესახვევი", "მე-8-ე შესახვევი", "3-й тупик"."""
    for token in re.findall(r"(?<![a-z])[ivx]+(?![a-z])", text.lower()):
        if token in ROMAN:
            return ROMAN[token]
    found = re.search(r"\d+", text)
    return int(found.group()) if found else None


def genitive(city: str) -> str:
    return city[:-1] + "ის" if city[-1] in "იაე" else city + "ს"


# --- Streets -----------------------------------------------------------------

@dataclass
class Street:
    names: list[str]  # Georgian, Russian, English, then other names
    kind: str
    core: list[str]  # the name as sounds, the surname last: ["alekwandr", "puwkin"]
    lane_no: int | None = None
    lead: str = ""  # "26" in "26 მაისის ქუჩა"
    aliases: list["Street"] = field(default_factory=list)
    listed: bool = True  # False when the street is not in the directory

    def label(self, asked: str) -> str:
        """The name in the alphabet the question came in: Russian, English or Georgian."""
        column = 0 if re.search("[ა-ჿ]", asked) else 1 if re.search("[а-яёіїєґ]", asked.lower()) else 2
        return next((n for n in self.names[column:column + 1] if n), self.names[0])


def parse_street(name: str, names: list[str]) -> Street | None:
    words = WORD.findall(name.lower())
    core = [sound(w) for w in words if len(w) >= 3 and not kind_of(w) and w not in ROMAN and w not in NOISE]
    if not core:
        return None
    kind = side_kind(words)
    lead = re.match(r"(\d+)\s+[^\W\d]{3,}", name)
    return Street(names, kind, core, ordinal(name) if kind != STREET else None, lead.group(1) if lead else "")


DIRECTORY = json.loads((Path(__file__).parent / "streets.json").read_text(encoding="utf-8"))["cities"]


@lru_cache(maxsize=None)
def streets_of(city: str) -> tuple[Street, ...]:
    streets = []
    for row in DIRECTORY.get(city, []):
        if street := parse_street(row[0], row):
            others = (parse_street(n, row) for n in row[3:] if re.search("[ა-ჿ]", n))
            street.aliases = [a for a in others if a and a.core != street.core]
            streets.append(street)
    return tuple(streets)


@lru_cache(maxsize=None)
def surnames_of(city: str) -> frozenset[str]:
    return frozenset(s.core[-1] for s in streets_of(city))


# --- The address asked about ---------------------------------------------------

@dataclass
class Address:
    city: str
    village: tuple[str, ...]  # as sounds
    village_name: str
    street: Street | None
    house: str
    rivals: list[Street]  # other streets with the same surname
    asked: str = ""  # the street as it was typed

    def describe(self) -> dict:
        about = {"city": latin(self.city), "village": self.village_name}
        if self.street:
            about |= {"street": self.street.label(self.asked), "house": self.house}
            if self.street.listed:
                about["street_ka"] = self.street.names[0]
            else:  # compared by sound, so a miss is less certain
                about["street_in_directory"] = False
        return {k: v for k, v in about.items() if v != ""}


def latin(georgian: str) -> str:
    """The national romanization: ქუთაისი -> Kutaisi."""
    letters = dict(zip("აბგდევზთიკლმნოპჟრსტუფქღყშჩცძწჭხჯჰ",
                       "a b g d e v z t i k l m n o p zh r s t u p k gh q sh ch ts dz ts ch kh j h".split()))
    return "".join(letters.get(c, c) for c in georgian).capitalize()


def find_city(text: str) -> str:
    words = [w for w in WORD.findall(text.lower()) if w not in NOISE and not w.startswith(("муниц", "munic", "მუნიც"))]
    joined = "".join(words)
    if joined in CITY_ALIASES:
        return CITY_ALIASES[joined]
    key = sound(joined)
    exact = [c for c in CITIES if sound(c) == key]
    close = exact or sorted((c for c in CITIES if len(key) >= 4 and ratio(sound(c), key) >= 0.85),
                            key=lambda c: -ratio(sound(c), key))
    if not close:
        raise AddressError("unknown_city", "For a village, pass its municipality centre as city and the village as village.")
    return close[0]


def split_house(text: str) -> tuple[str, str]:
    text = " ".join(re.sub(r"[,;№#]", " ", text.lower()).split())
    found = re.search(r"\s(\d+\s?(?:/\d+)?[а-яa-zა-ჿ]?)$", text)
    if found and WORD.search(text[: found.start()]):
        return re.sub(r"\s?(?:дом|д\.?|სახლი)$", "", text[: found.start()]), re.sub(r"\s", "", found.group(1))
    return text, ""


def find_street(text: str, city: str) -> tuple[Street, list[Street]]:
    asked = parse_street(text, [text])
    if not asked:
        raise AddressError("no_street_name", "The street has no recognizable name.")
    streets = streets_of(city)
    for same in (lambda a, b: a == b, lambda a, b: min(len(a), len(b)) >= 4 and ratio(a, b) >= 0.84):
        hits = []
        for s in streets:
            if s.kind != asked.kind or (asked.lane_no and s.lane_no != asked.lane_no) or s.lead != asked.lead:
                continue
            for name in (s.core, *([sound(w) for w in WORD.findall(n.lower())] for n in s.names[1:])):
                if all(any(same(w, t) for t in name) for w in asked.core):
                    # A hit on the surname beats one on a first name.
                    hits.append((any(same(w, s.core[-1]) for w in asked.core), s))
                    break
        if hits:
            break
    else:
        asked.listed = False
        return asked, []
    if any(surname for surname, _ in hits):
        hits = [h for h in hits if h[0]]
    found = [s for _, s in hits]
    # აღმაშენებლის and აღმაშენებელის are one name: add the other spelling's streets.
    names = {" ".join(s.core) for s in found}
    found += [s for s in streets if s.kind == asked.kind and s.lane_no == found[0].lane_no and s.lead == asked.lead
              and " ".join(s.core) not in names and any(ratio(" ".join(s.core), n) >= 0.93 for n in names)]
    typed = [FULL_KINDS.get(w, w[:4]) for w in WORD.findall(text) if kind_of(w) == STREET and (len(w) >= 5 or w in FULL_KINDS)]
    if typed and (narrowed := [s for s in found if any(t in " ".join(s.names).lower() for t in typed)]):
        found = narrowed
    # The map writes some streets twice, and some without the first name.
    unique: list[Street] = []
    for s in sorted(found, key=lambda s: (-len(s.core), "გამზ" not in s.names[0])):
        name = " ".join(s.core)
        twin = next((u for u in unique if s.lane_no == u.lane_no
                     and (ratio(name, " ".join(u.core)) >= 0.85 or set(s.core) <= set(u.core))), None)
        if not twin:
            unique.append(replace(s, aliases=list(s.aliases)))
        elif s.core != twin.core:
            twin.aliases.append(s)
    if len(unique) > 1:
        exact = [s for s in unique if sorted(s.core) == sorted(asked.core)]
        if len(exact) != 1:
            raise AddressError("ambiguous_street", "Ask the user which street it is.", [u.label(text) for u in unique[:10]])
        unique = exact
    street = unique[0]
    name = " ".join(street.core)
    rivals = [
        s for s in streets
        if s.kind in (STREET, street.kind) and len(s.core) > 1 and alike(s.core[-1], street.core[-1])
        and ratio(" ".join(s.core), name) < 0.85 and not set(s.core) <= set(street.core)
    ]
    return street, rivals


def find_address(city: str, street: str = "", house: str = "", village: str = "") -> Address:
    place = find_city(city)
    street, number = split_house(street)
    house = re.sub(r"\s", "", house.lower()) or number
    if not re.match(r"\d", house):
        house = ""
    village_words = [w for w in WORD.findall(village.lower()) if w not in NOISE and w not in ("село", "с", "village")]
    found, rivals = None, []
    if street.strip():
        if village_words:  # the directory holds the city's own streets only
            found = parse_street(street, [street])
            if found:
                found.listed = False
        else:
            found, rivals = find_street(street, place)
    if not found and not village_words:
        raise AddressError("no_street", "Pass a street or a village.")
    return Address(place, tuple(map(sound, village_words)), village.strip(), found, house, rivals, street)


# --- Matching ------------------------------------------------------------------

@dataclass
class Spot:
    """One place from a notice. The village is empty for the city itself."""
    street: str = ""
    village: str = ""
    sure: bool = True  # False when it may lie outside the city


def join_houses(parts: list[str]) -> list[str]:
    """"პუშკინის 79", "81", "81ა": bare numbers belong to the street before them."""
    out: list[str] = []
    for part in (p.strip() for p in parts):
        if out and re.fullmatch(r"(?:(?:კენტი|ლუწი)?\s*(?:ნომრები)?\s*[Nn№#]?\s*)?\d+\s?[ა-ჿ]?(?:[\s\-–]+\d+)?\s*(?:და\s*\d+)?\s*(?:\([^)]*\))?", part):
            out[-1] += " | " + part
        elif part:
            out.append(part)
    return out


def village_spot(text: str) -> Spot:
    """What follows "სოფ.": "ქვემო ხანდაკი", "ჩაქვი. ხუსეინ ბეჟანიძის ქუჩა" or "ახალდაბა ყაზბეგის ქ"."""
    village, _, street = (p.strip() for p in re.split("([.:])", text.strip(" .:"), maxsplit=1)) if re.search("[.:]", text.strip(" .:")) else (text, "", "")
    if not street and any(kind_of(w) for w in WORD.findall(village)):
        village, _, street = village.partition(" ")
    return Spot(street, village=village)


def house_fits(house: str, text: str) -> int:
    """Is the house among the numbers of a notice? No numbers means the whole street."""
    text = re.sub(r"მე-\d+(-ე)?|\d+-(ე|ლი|ელი)(?![ა-ჿ])", " ", text)
    numbers = re.findall(r"((?:კენტ|ლუწ)[ა-ჿ]*[^\d|]*)?(\d+)\s?(?:[ა-ჿa-z](?![ა-ჿa-z]))?(?:\s*[-–][\s\-–]*(\d+))?\s*(\([^)]*\))?",
                         text.lower())
    if not numbers:
        return YES
    if not house:
        return MAYBE
    mine = int(re.match(r"\d+", house).group())
    for before, first, last, after in numbers:
        if int(first) == mine:
            return YES
        if last and int(first) <= mine <= int(last):
            side = before + after
            odd = "კენტ" in side
            if (odd or "ლუწ" in side) and odd != bool(mine % 2):
                continue
            return YES
    return NO


def name_fits(street: Street, address: Address, text: str) -> tuple[int, int]:
    """(how well the street's name fits, where it ends in the text)."""
    low = text.lower()
    if street.lead and not re.search(rf"(?<!\d){street.lead}(?!\d)", low):
        return NO, 0
    known = surnames_of(address.city)
    tokens = [(m.group(), m.end()) for m in re.finditer("[ა-ჿ]+", low)]
    surname, given = street.core[-1], street.core[:-1]
    others = [g for r in address.rivals for g in r.core[:-1]]
    for i, (word, end) in enumerate(tokens):
        root = sound(word)
        if len(word) < 3 or kind_of(word) or (root != surname and (root in known or not alike(root, surname))):
            continue
        before = tokens[i - 1][0] if i else ""
        if before in NOISE or kind_of(before) or before in (address.city, genitive(address.city)):
            before = ""
        if stem(word) in TITLES and len(before) < 3:
            continue
        if len(before) >= 3:
            first = sound(before)
            if not given:
                return (MAYBE if street.listed else YES), end
            if any(alike(first, g) or ratio(first, g) >= 0.75 for g in given):
                return YES, end
            if stem(word) in TITLES or any(ratio(first, g) >= 0.75 for g in others):
                continue
            return MAYBE, end
        if before and given:  # an initial: "ს. ხიმშიაშვილის"
            letter = sound(before)[:1]
            theirs = any(g[0] == letter for g in others)
            if any(g[0] == letter for g in given):
                return (MAYBE if theirs else YES), end
            if theirs:
                continue
            return MAYBE, end
        return (MAYBE if address.rivals else YES), end
    return NO, 0


def street_fits(address: Address, text: str) -> int:
    best = NO
    for street in (address.street, *address.street.aliases):
        fits, end = name_fits(street, address, text)
        if not fits:
            continue
        side = side_kind(WORD.findall(text.lower()))
        if side == STREET and street.kind == STREET:
            fits = min(fits, house_fits(address.house, text[end:]))
        elif side == street.kind:
            theirs = ordinal(text)
            if theirs != street.lane_no:
                fits = NO if theirs and street.lane_no else MAYBE
        else:  # a lane of our street, or the street of our lane
            fits = MAYBE
        best = max(best, fits)
    return best


def spot_fits(address: Address, spot: Spot) -> int:
    if address.village:
        named = spot.village or spot.street
        words = [sound(w) for w in re.findall("[ა-ჿ]{3,}", named)]
        if not all(any(alike(w, v) for w in words) for v in address.village):
            return NO
        rest = spot.street if spot.village else ""
        if not rest:
            return YES
        return street_fits(address, rest) if address.street else MAYBE
    if not address.street or not spot.street:
        return NO
    fits = street_fits(address, spot.street)
    return min(fits, MAYBE) if spot.village or not spot.sure else fits
