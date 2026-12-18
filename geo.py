"""Location filter: stop posts about other regions, keep the ones about Kyiv.

A post is stopped when it names a place from the "block" list and no place from
the "allow" list. "з Київщини" (where a drone flies FROM) does not count as allow.

Places are matched by word stems, so declensions work: "харків" finds Харківщину,
and Харкові / Харковом through the і→о variant added to every stem. When two stems fit a word the longest wins: Васильківка (block) beats
Васильків (allow). DEFAULT_PLACES only seeds the database on the first run: after
that every place, stem and topic is edited from the admin page.
"""

import re
import sqlite3
import time

# (name, kind, stems). Seed only: the admin page owns this list afterwards.
DEFAULT_PLACES = [
    ("Київ", "allow", "київ, києв, киев"),
    ("Київщина", "allow", "київщин, київська, київської, київській, київську, киевск"),
    ("Райони Києва", "allow", "дарниц, оболон, троєщин, голосіїв, святошин, печерськ, деснянськ, жулян, пуща"),
    ("Міста Київщини", "allow",
     "бровар, бориспіл, борисполя, бориспол, буча, бучі, бучу, ірпін, вишгород, обухів, обухов, церкв, "
     "фастів, фастов, васильків, василькова, василькові, бородянк, макарів, макарова, іванків, іванкова, "
     "іванкові, красятич, гостомел, ворзел, боярк, українк, переяслав, яготин, березан, кагарлик, богуслав, "
     "тетіїв, сквир, миронівк, баришівк, димер, вишнев, козин, чорнобил, поліськ"),
    ("Вінниччина", "block", "вінниц, вінниччин, винниц"),
    ("Волинь", "block", "волин, луцьк, луцк, ковел"),
    ("Дніпропетровщина", "block",
     "дніпр, днепр, кривий ріг, кривого, кривому, нікопол, павлоград, кам'янськ, синельников, марганц, "
     "межов, просян, васильківк, славгород, покровськ"),
    ("Донеччина", "block",
     "донеч, донецьк, донецк, донбас, маріупол, краматорськ, слов'янськ, бахмут, костянтинівк, дружківк, "
     "лиман, білозерськ"),
    ("Житомирщина", "block",
     "житомир, коростен, бердичів, бердичев, звягел, овруч, народич, іршанськ, хорошів, корнин"),
    ("Закарпаття", "block", "закарпат, ужгород, мукачев, мукачів"),
    ("Запоріжжя", "block", "запоріж, запоріз, запорож, мелітопол, бердянськ, енергодар, вільнянськ, оріхів"),
    ("Франківщина", "block", "франків, франковск, прикарпат"),
    ("Кіровоградщина", "block", "кіровоград, кропивниц, олександрі"),
    ("Луганщина", "block", "луган, сєвєродонецьк, лисичанськ"),
    ("Львівщина", "block", "львів, львов, дрогобич, стрий"),
    ("Миколаївщина", "block", "миколаїв, николаев, вознесенськ, первомайськ"),
    ("Одещина", "block", "одес, одещин, ізмаїл, измаил, чорноморськ, южн, білгород-дністров"),
    ("Полтавщина", "block", "полтав, кременчук, миргород, лубн, гадяч, хорол, комишн"),
    ("Рівненщина", "block", "рівне, рівного, рівному, рівненщин, рівненськ, ровно, вараш"),
    ("Сумщина", "block",
     "суми, сумах, сумам, сумщин, сумськ, конотоп, шостк, глухів, глухов, охтирк, кролевец, ромн"),
    ("Тернопільщина", "block", "тернопіл, тернопол"),
    ("Харківщина", "block",
     "харків, харьков, ізюм, изюм, куп'янськ, балакл, лозов, чугуїв, вовчанськ, барвінков, салтів"),
    ("Херсонщина", "block", "херсон, каховк"),
    ("Хмельниччина", "block", "хмельниц, хмельниччин, кам'янець, славут, шепетівк"),
    ("Черкащина", "block", "черкащин, черкас, умань, умані, сміла, смілі, корсун, золотонош, канів, канев, звенигородк, чигирин, шпол, тальн, жашків, христинівк, монастирищ"),
    ("Чернівеччина", "block", "чернівеччин, чернівц, буковин"),
    ("Чернігівщина", "block",
     "чернігів, чернигов, ніжин, прилук, сновськ, корюківк, городн, козелец, олишівк, славутич"),
]
DEFAULT_TOPIC = "Радар"  # the location filter starts switched on only here

# A section header: a line that is just a name or two and a colon ("Черкащина:", "🔴 Сумщина:").
_HEADER = re.compile(r"^[^a-zа-яіїєґ]*[a-zа-яіїєґ'-]+(?:[ \t]+[a-zа-яіїєґ'-]+){0,2}[ \t]*:[\s\W]*$")
ORIGIN = {"з", "із", "зі", "від"}  # "з Київщини": where it comes from, not where it goes
WORD = re.compile(r"[a-zа-яіїєґ'-]+")
ENDINGS = sorted(["ами", "ями", "ого", "ому", "ою", "ею", "ям", "ом", "ем", "ах", "ях", "ої", "ій", "ий",
                  "а", "я", "у", "ю", "і", "и", "е", "є", "о", "ь", "й"], key=len, reverse=True)
# Chips: capitalised names after a direction word, or a "Header:" at a line start.
_PREP = (r"(?:курсом\s+на|курс\s+на|курс|в\s+напрямку|у\s+напрямку|напрямку|в\s+районі|у\s+районі|"
         r"районі|у\s+бік|в\s+бік|біля|над|повз|на|між|до)")
_NAME = r"[А-ЯІЇЄҐ][а-яіїєґ'’ʼ]+(?:-[А-ЯІЇЄҐа-яіїєґ][а-яіїєґ'’ʼ]+)*(?:[ \t]+[А-ЯІЇЄҐ][а-яіїєґ'’ʼ]+)?"
_CHIP = re.compile(rf"\b{_PREP}[ \t]+({_NAME}(?:[ \t]*(?:/|,|[ \t]та[ \t]|[ \t]і[ \t]|[ \t]й[ \t])[ \t]*{_NAME})*)")
_HEAD = re.compile(rf"^[ \t]*({_NAME})[ \t]*:", re.M)
# Accusative / genitive / instrumental back to the dictionary form, good enough for a label.
_NOMINATIVE = [("кою", "ка"), ("ку", "ка"), ("ки", "ка"), ("ну", "на"), ("ню", "ня"), ("ою", "а"), ("ом", "")]


def norm(text: str) -> str:
    return (text or "").lower().replace("’", "'").replace("ʼ", "'")


def parse_stems(stems: str) -> list[str]:
    out = []
    for s in re.split(r"[,\n]", norm(stems)):
        s = s.strip()
        if len(s) >= 3 and s not in out:
            out.append(s)
    return out


def stems_for(name: str) -> list[str]:
    """Stems for a new place name: "Малокатеринівка" -> малокатеринівк (fits every case)."""
    words = [w for w in WORD.findall(norm(name)) if len(w) >= 3]
    if not words:
        return []
    w = max(words, key=len)  # "Білий Колодязь": the rarer, longer word
    stem = w
    for e in ENDINGS:
        if w.endswith(e) and len(w) - len(e) >= 4:
            stem = w[: -len(e)]
            break
    return [stem]


def variants(stem: str) -> list[str]:
    """Харків / Харкова, Миколаїв / Миколаєва, Тернопіль / Тернополя: і turns into о in other cases."""
    out = [stem]
    for end, repl in (("ів", "ов"), ("їв", "єв"), ("іл", "ол")):
        if stem.endswith(end) and len(stem) > 4:
            out.append(stem[: -len(end)] + repl)
    return out


def nominative(word: str) -> str:
    for end, repl in _NOMINATIVE:
        if word.endswith(end) and len(word) - len(end) >= 4:
            return word[: -len(end)] + repl
    return word


def candidates(text: str) -> list[str]:
    """Place-like names in a post, in the order they appear."""
    found = []
    for m in _CHIP.finditer(text or ""):
        found += re.split(r"[ \t]*(?:/|,|[ \t]та[ \t]|[ \t]і[ \t]|[ \t]й[ \t])[ \t]*", m.group(1))
    found += [m.group(1) for m in _HEAD.finditer(text or "")]
    out = []
    for name in found:
        name = name.strip().replace("’", "'").replace("ʼ", "'")
        if name and name not in out:
            out.append(name)
    return out


class Places:
    def __init__(self, db: sqlite3.Connection):
        self.db = db
        fresh = not db.execute("SELECT 1 FROM sqlite_master WHERE name='places'").fetchone()
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS places (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL UNIQUE COLLATE NOCASE,
                kind TEXT NOT NULL,          -- "block": stop posts about it; "allow": always keep
                stems TEXT NOT NULL,         -- comma-separated word starts
                hits INTEGER NOT NULL DEFAULT 0,
                created REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS place_topics (topic_id INTEGER PRIMARY KEY);  -- where it applies
            """
        )
        if fresh:
            now = time.time()
            db.executemany("INSERT INTO places (name, kind, stems, created) VALUES (?, ?, ?, ?)",
                           [(n, k, ", ".join(parse_stems(s)), now) for n, k, s in DEFAULT_PLACES])
            row = db.execute("SELECT id FROM topics WHERE name=? COLLATE NOCASE", (DEFAULT_TOPIC,)).fetchone() \
                if db.execute("SELECT 1 FROM sqlite_master WHERE name='topics'").fetchone() else None
            if row:
                db.execute("INSERT INTO place_topics VALUES (?)", (row[0],))
            db.commit()
        self._table = None

    # ---------- matching ----------

    def _stems(self) -> list[tuple[str, int, str, str]]:
        if self._table is None:
            rows = []
            for pid, name, kind, stems in self.db.execute("SELECT id, name, kind, stems FROM places"):
                for s in parse_stems(stems):
                    rows += [(v, pid, name, kind) for v in variants(s)]
            self._table = sorted(rows, key=lambda r: -len(r[0]))
        return self._table

    def find(self, text: str) -> list[tuple[int, str, str, str]]:
        """(place id, name, kind, the word) for every place named in the text.

        Under a "Черкащина:" header (a region from the block list) the places that follow
        belong to that region, so an allow name there is a namesake: "Корсунь-Шевченківський"
        or "Богуслав" near Pavlohrad is not the Kyiv-region town. Such matches are skipped,
        except a region itself ("Київщину"): regions have no namesakes.
        """
        out, foreign = [], False
        for line in norm(text).splitlines():
            found = self._find_line(line)
            if _HEADER.match(line):  # a new section starts
                foreign = any(k == "block" for _, _, k, _ in found)
            elif foreign:
                found = [f for f in found if f[2] != "allow" or f[1].lower().endswith("щина")]
            out += found
        return out

    def _find_line(self, low: str) -> list[tuple[int, str, str, str]]:
        table = self._stems()
        multi = [r for r in table if " " in r[0]]
        out, prev = [], ""
        for m in WORD.finditer(low):
            w = m.group(0)
            for s, pid, name, kind in multi:  # "кривий ріг"
                if low.startswith(s, m.start()):
                    out.append((pid, name, kind, s))
                    break
            else:
                for s, pid, name, kind in table:
                    if " " not in s and w.startswith(s):
                        if not (kind == "allow" and prev in ORIGIN):
                            out.append((pid, name, kind, w))
                        break
            prev = w
        return out

    def verdict(self, text: str) -> tuple[list[str], list[str]]:
        """(blocked place names, allowed place names) named in the text."""
        found = self.find(text)
        block = list(dict.fromkeys(n for _, n, k, _ in found if k == "block"))
        allow = list(dict.fromkeys(n for _, n, k, _ in found if k == "allow"))
        return block, allow

    def check(self, text: str, topic_id: int | None) -> str | None:
        """The place that stops this post, or None."""
        if topic_id is None or topic_id not in self.topics():
            return None
        found = self.find(text)
        if not found or any(k == "allow" for _, _, k, _ in found):
            return None
        pid, name = next((p, n) for p, n, k, _ in found if k == "block")
        self.db.execute("UPDATE places SET hits = hits + 1 WHERE id=?", (pid,))
        self.db.commit()
        return name

    def suggest(self, text: str) -> list[dict]:
        """Chips for a post: places we know (and how) and names we don't know yet."""
        out, seen = [], set()
        for pid, name, kind, _ in self.find(text):
            if pid not in seen:
                seen.add(pid)
                out.append({"name": name, "kind": kind, "id": pid})
        known = [norm(c["name"]) for c in out]
        for raw in candidates(text):
            hit = self.find(raw)
            if hit:  # already covered by a place in the list
                continue
            name = " ".join(nominative(w) for w in raw.split())
            if norm(name) not in known:
                known.append(norm(name))
                out.append({"name": name, "kind": None, "id": None})
        return out

    # ---------- editing ----------

    def all(self) -> list[dict]:
        return [{"id": i, "name": n, "kind": k, "stems": s, "hits": h} for i, n, k, s, h in self.db.execute(
            "SELECT id, name, kind, stems, hits FROM places ORDER BY kind, name")]

    def topics(self) -> list[int]:
        return [t for (t,) in self.db.execute("SELECT topic_id FROM place_topics")]

    def set_topic(self, topic_id: int, on: bool) -> None:
        if on:
            self.db.execute("INSERT OR IGNORE INTO place_topics VALUES (?)", (topic_id,))
        else:
            self.db.execute("DELETE FROM place_topics WHERE topic_id=?", (topic_id,))
        self.db.commit()

    def add(self, name: str, kind: str, stems: str = "") -> int:
        name = re.sub(r"\s+", " ", (name or "").strip())
        if kind not in ("block", "allow"):
            raise ValueError("невідомий список")
        st = parse_stems(stems) or stems_for(name)
        if not name or not st:
            raise ValueError("назва місця закоротка")
        row = self.db.execute("SELECT id, stems FROM places WHERE name=?", (name,)).fetchone()
        if row:  # same name again: move it to this list and keep its stems
            self.db.execute("UPDATE places SET kind=?, stems=? WHERE id=?",
                            (kind, ", ".join(dict.fromkeys(parse_stems(row[1]) + st)), row[0]))
            pid = row[0]
        else:
            pid = self.db.execute("INSERT INTO places (name, kind, stems, created) VALUES (?, ?, ?, ?)",
                                  (name, kind, ", ".join(st), time.time())).lastrowid
        self.db.commit()
        self._table = None
        return pid

    def update(self, pid: int, name: str | None = None, kind: str | None = None,
               stems: str | None = None) -> None:
        if name is not None and name.strip():
            self.db.execute("UPDATE places SET name=? WHERE id=?", (re.sub(r"\s+", " ", name.strip()), pid))
        if kind in ("block", "allow"):
            self.db.execute("UPDATE places SET kind=? WHERE id=?", (kind, pid))
        if stems is not None:
            st = parse_stems(stems)
            if not st:
                raise ValueError("потрібна хоча б одна основа слова від 3 літер")
            self.db.execute("UPDATE places SET stems=? WHERE id=?", (", ".join(st), pid))
        self.db.commit()
        self._table = None

    def delete(self, pid: int) -> None:
        self.db.execute("DELETE FROM places WHERE id=?", (pid,))
        self.db.commit()
        self._table = None

    def preview(self, limit: int = 400) -> list[dict]:
        """Recent posts in the filter's topics and what it would do with each named place."""
        topics = self.topics()
        if not topics:
            return []
        out = []
        q = ",".join("?" * len(topics))
        for pid, src, text in self.db.execute(
                f"SELECT id, source_title, text FROM posts WHERE topic_id IN ({q}) ORDER BY ts DESC LIMIT ?",
                (*topics, limit)):
            block, allow = self.verdict(text or "")
            if block:
                out.append({"id": pid, "source": src, "text": (text or "")[:200], "stopped": not allow,
                            "place": block[0], "kept_by": allow[0] if allow else None})
        return out
