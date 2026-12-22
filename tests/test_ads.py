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


SHOP = [
    ["Хаш all inclusive за 450₴!", "Встигніть забронювати", "☎️0674672828"],
    ["Замовляй один бургер та отримуй ще один у подарунок!", "+38(050) 665 13 26"],
    ["Сет Філадельфія за 499 грн, знижка 32%"],
    ["Новорічний розпродаж, знижки до 29%", "📍 вул. Сумська, 78"],
]


@pytest.mark.parametrize("lines", SHOP)
def test_shop_ad_needs_no_telegram_link(lines):
    v = ads.check(post(lines))
    assert v.is_ad and v.reasons[0].startswith("пропозиція «")


@pytest.mark.parametrize("text", [
    "Компанія опублікувала пост про фінішний розпродаж та небачені знижки.",          # an offer alone
    "Долар дешевшає: у банках валюту можна купити в середньому по 45,60 грн",         # a price and a call alone
    "Рятувальники працюють за адресою вул. Сумська, 78. Телефон гарячої лінії 0674672828",
])
def test_news_with_one_sign_is_not_a_shop_ad(text):
    assert not ads.check(post([text])).is_ad


def test_long_digest_needs_two_more_signs():
    digest = [NEWS, NEWS, NEWS, "Мережа оголосила розпродаж.", "Бензин коштує 60 грн."]
    assert not ads.check(post(digest)).is_ad
    assert ads.check(post(digest + ["Замовляй зараз"])).is_ad


def test_tracked_link_counts_only_next_to_an_offer():
    f = post(["Шалений розпродаж парфумерії"])
    assert not ads.check(f).is_ad
    f.tracked = True
    assert ads.check(f).is_ad
    news = post(["Уряд ухвалив рішення"])
    news.tracked = True
    assert ads.check(news).score == 0


def test_shop_ad_with_its_channel_in_the_last_line_is_not_a_source_credit():
    catalog = "Сьомга слабосолона, філе, 200 г, 259,90 грн, знижка. " * 6
    f = post([catalog, "Підписуйтеся на Telegram-канал РОСТ"], {"@shop": 4}, {"@shop": {"рост"}})
    assert ads.check(f).is_ad


def test_giveaway_passes_even_with_invites_and_buttons():
    f = post(["РОЗІГРАШ 45 000 ГРН", "Серед купи призів", "Підписатися на Про Бізнес"], {"+abc": 10}, buttons=1)
    assert not ads.check(f).is_ad


@pytest.mark.parametrize("line", ["Купуй каву від 200 грн і бери участь", "Серед усіх, хто задонатить від 260 гривень",
                                  "Промокод на ставку в казино, підпишись"])
def test_giveaway_you_pay_for_is_an_ad(line):
    assert ads.check(post(["Великий розіграш призів", line], {"+abc": 0})).is_ad
    if "грн" in line or "гривень" in line:
        assert ads.check(post(["Великий розіграш призів", line])).is_ad


def test_words_match_from_the_start_and_can_be_changed():
    words = ads.Words(offer=("акційн",), action=())
    assert ads.check(post(["Акційна піца 99 грн"]), words=words).is_ad
    assert not ads.check(post(["Знижка, піца 99 грн"]), words=words).is_ad
    assert not ads.check(post(["Реакційна маса, 99 грн"]), words=words).is_ad
