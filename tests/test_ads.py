import pytest

import ads

NEWS = ("Уряд ухвалив рішення про нові правила для енергетики. " * 6).strip()


def post(lines, targets=None, anchors=None, buttons=0, referral=False):
    return ads.Features(lines, targets or {}, buttons, referral, anchors or {})


@pytest.mark.parametrize("url, target", [
    ("https://t.me/chan/123", ("chan", False)),
    ("t.me/chan", ("chan", True)),
    ("https://t.me/+AbCd", ("+AbCd", True)),
    ("https://t.me/joinchat/xyz", ("+xyz", True)),
    ("https://t.me/c/123/45", ("123", False)),
    ("https://example.com/news", None),
])
def test_tg_target(url, target):
    assert ads._tg_target(url) == target


def test_own_bot_is_not_promo():
    assert ads.is_own("kyiv_newsbot", "kyiv_news")
    assert not ads.is_own("other_channel", "kyiv_news")


def test_invite_in_a_short_post_is_an_ad():
    v = ads.check(post(["Підписуйся, тут найкращі меми", "t.me/+abc"], {"+abc": 0}))
    assert v.is_ad
    assert v.targets == {"+abc"}


def test_news_without_links_is_not_an_ad():
    assert not ads.check(post([NEWS])).is_ad


def test_allowed_and_footer_targets_are_not_promo():
    f = post(["Підписуйся", "@friends"], {"@friends": 0})
    assert not ads.check(f, allowed={"friends"}).is_ad
    assert not ads.check(f, footer=(set(), {"@friends"}, False)).is_ad


def test_long_post_without_ad_words_stays_below_threshold():
    long_text = ("Детальний розбір подій дня з коментарями експертів. " * 20).strip()
    v = ads.check(post([long_text, "t.me/+invite"], {"+invite": 0}))
    assert not v.is_ad
    assert "довгий пост без рекламних слів" in v.reasons


def test_source_credit_in_the_last_line_is_not_an_ad():
    f = post([NEWS, "Радіо Свобода"], {"@svoboda": 13}, {"@svoboda": {"радіо свобода"}})
    v = ads.check(f)
    assert not v.is_ad
    assert v.reasons[0].startswith("посилання на джерело")


def test_footer_learns_repeated_lines():
    footers = ads.Footers()
    for i in range(ads.Footers.MIN_POSTS):
        footers.learn(1, post([f"Новина номер {i}", "➡ Підписатися"]))
    lines, _, _ = footers.footer(1)
    assert "підписатися" in lines
    assert footers.known(1)
