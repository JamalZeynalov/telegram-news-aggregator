import pytest

import reasons
from reasons import Kind, Reason

# The admin page and its English phrase list match these exact texts.
TEXTS = [
    (Reason.keyword("казино"), "ключове слово «казино»"),
    (Reason.place("Сумщина"), "локація «Сумщина»"),
    (Reason.category("Тривоги", 0.874, 3), "категорія «Тривоги» (87%)"),
    (Reason.ad("запрошення в канал +x"), "реклама: запрошення в канал +x"),
    (Reason.dup("Канал А", 0.91), "як у «Канал А» (91%)"),
    (Reason.similar("Канал А", 0.82), "схоже на «Канал А» (82%)"),
    (reasons.REMOVED, "прибрано з групи вручну"),
    (reasons.REPLACED, "замінено тим самим постом з фото"),
    (reasons.RELEASED, "переслано вручну"),
    (reasons.PHOTO_VERSION, "замінив той самий пост без фото"),
]


@pytest.mark.parametrize("reason, text", TEXTS)
def test_text(reason, text):
    assert reason.text == text


@pytest.mark.parametrize("reason, text", TEXTS)
def test_legacy_text_parses_back(reason, text):
    assert reasons.parse_legacy(text) == (reason.kind, reason.detail)


def test_unknown_legacy_text():
    assert reasons.parse_legacy("щось інше") is None
    assert reasons.parse_legacy(None) is None
    assert reasons.parse_legacy("категорія «А» (90%)") == (Kind.CATEGORY, "А")
    assert reasons.parse_legacy("замінено версією з відео") == (Kind.REPLACED, "")


def test_failed_forward_text():
    assert Reason.failed("CHAT_WRITE_FORBIDDEN").text == "не вдалося переслати: CHAT_WRITE_FORBIDDEN"
