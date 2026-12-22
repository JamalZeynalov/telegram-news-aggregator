import pytest

import ads
import dedup as dd
from settings import Settings


@pytest.fixture
def settings(store):
    return Settings(store)


def test_defaults(settings):
    assert settings.dedup_mode == dd.DEFAULT_MODE
    assert settings.dedup_threshold == dd.DEFAULT_THRESHOLD
    assert settings.dedup_recent_threshold == dd.DEFAULT_RECENT_THRESHOLD
    assert settings.dedup_alone == set()
    assert settings.ads_enabled is True
    assert settings.ads_allowed == set()
    assert settings.relay_chat is None
    assert settings.own_chats == set()
    assert settings.stats_apart({1, 7}) is None


def test_dedup_values_are_validated(settings):
    settings.dedup_mode = "on"
    assert settings.dedup_mode == "on"
    with pytest.raises(ValueError):
        settings.dedup_mode = "sometimes"
    settings.dedup_threshold = 2
    settings.dedup_recent_threshold = 0.1
    assert (settings.dedup_threshold, settings.dedup_recent_threshold) == (0.99, 0.5)
    assert settings.dedup_recent_minutes == 30
    settings.dedup_recent_minutes = 45
    assert settings.dedup_recent_minutes == 45
    settings.dedup_recent_minutes = 0
    assert settings.dedup_recent_minutes == 1


def test_alone_topics(settings):
    settings.set_dedup_alone(7, True)
    settings.set_dedup_alone(3, True)
    settings.set_dedup_alone(3, False)
    assert settings.dedup_alone == {7}


def test_allowed_ads(settings):
    settings.allow_ads(["@a", "+b", " "])
    settings.disallow_ads("@a")
    assert settings.ads_allowed == {"+b"}
    settings.ads_enabled = False
    assert settings.ads_enabled is False


def test_plumbing(settings, store):
    settings.relay_chat = -1001
    store.set_setting("control_chat", "-1002")
    assert settings.relay_chat == -1001
    assert settings.own_chats == {-1001, -1002}
    settings.mark_bot_admin_in(-1001)
    settings.mark_bot_admin_in(-1003)
    assert settings.bot_admin_in == {-1001, -1003}


def test_stats_apart_must_be_an_existing_topic(settings):
    settings.set_stats_apart(7)
    assert settings.stats_apart({1, 7}) == 7
    assert settings.stats_apart({1}) is None
    settings.set_stats_apart(None)
    assert settings.stats_apart({1, 7}) is None


def test_ad_words_start_built_in_and_are_edited(settings):
    assert settings.ad_words == ads.Words()
    settings.add_ad_word("offer", "  Акційна   ЦІНА ")
    settings.add_ad_word("offer", "акційна ціна")
    assert settings.ad_words.offer == (*ads.OFFER_WORDS, "акційна ціна")
    settings.drop_ad_word("offer", "знижк")
    assert "знижк" not in settings.ad_words.offer
    for word in ads.ACTION_WORDS:
        settings.drop_ad_word("action", word)
    assert settings.ad_words.action == ()  # an emptied list stays empty
    with pytest.raises(ValueError):
        settings.add_ad_word("offer", "аб")
    with pytest.raises(ValueError):
        settings.add_ad_word("other", "слово")
