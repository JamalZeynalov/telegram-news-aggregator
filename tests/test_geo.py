import pytest

import geo

RADAR = 7


@pytest.fixture
def places(store):
    p = geo.Places(store.db)
    p.set_topic(RADAR, True)
    return p


@pytest.mark.parametrize("text, place", [
    ("Вибухи в Харкові", "Харківщина"),
    ("Шахед над Харковом", "Харківщина"),
    ("Шахеди з Київщини курсом на Чернігівщину", "Чернігівщина"),  # "з Київщини": where it flies from
    ("Загроза для Васильківки", "Дніпропетровщина"),  # the longest stem wins over Васильків
    ("Черкащина:\nБогуслав, Корсунь", "Черкащина"),  # namesakes under a foreign region header
])
def test_stops_posts_about_other_regions(places, text, place):
    assert places.check(text, RADAR) == place


@pytest.mark.parametrize("text", [
    "Шахед курсом на Київ",
    "Вибухи в Харкові та Києві",  # one allowed place keeps the post
    "Загроза для Василькова",
    "Новини без жодних назв",
])
def test_keeps_posts_about_home_or_without_places(places, text):
    assert places.check(text, RADAR) is None


def test_applies_only_in_its_topics(places):
    assert places.check("Вибухи в Харкові", topic_id=1) is None
    assert places.check("Вибухи в Харкові", topic_id=None) is None


def test_counts_hits(places):
    places.check("Вибухи в Харкові", RADAR)
    assert next(p["hits"] for p in places.all() if p["name"] == "Харківщина") == 1


def test_new_place_matches_its_declensions(places):
    places.add("Малокатеринівка", "block")
    assert places.check("Загроза для Малокатеринівки", RADAR) == "Малокатеринівка"


def test_same_name_again_moves_place_to_the_other_list(places):
    pid = places.add("Малокатеринівка", "block")
    assert places.add("Малокатеринівка", "allow") == pid
    assert places.check("Загроза для Малокатеринівки", RADAR) is None


def test_rejects_bad_input(places):
    with pytest.raises(ValueError):
        places.add("Х", "block")
    with pytest.raises(ValueError):
        places.add("Малокатеринівка", "maybe")


def test_stems_and_variants():
    assert geo.stems_for("Малокатеринівка") == ["малокатеринівк"]
    assert geo.variants("харків") == ["харків", "харков"]
    assert geo.parse_stems("Київ, київ,  ab, Ірпінь") == ["київ", "ірпінь"]


def test_suggest_offers_known_and_new_names(places):
    chips = places.suggest("Шахед курсом на Харків. Ще один у районі Малокатеринівки")
    assert {"name": "Харківщина", "kind": "block"}.items() <= chips[0].items()
    assert any(c["name"] == "Малокатеринівка" and c["kind"] is None for c in chips)
