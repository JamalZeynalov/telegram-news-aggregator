import asyncio
import io

import pytest
from PIL import Image

from telegram_io import Albums, post_link, square_jpeg


class Chat:
    def __init__(self, chat_id, username=None):
        self.id, self.username = chat_id, username


def test_post_links():
    assert post_link(Chat(123, "news"), 5) == "https://t.me/news/5"
    assert post_link(Chat(123), 5) == "https://t.me/c/123/5"


def test_group_picture_is_a_centred_square():
    buf = io.BytesIO()
    Image.new("RGB", (300, 100), "red").save(buf, "PNG")
    out = Image.open(io.BytesIO(square_jpeg(buf.getvalue())))
    assert out.size == (640, 640) and out.format == "JPEG"


def test_not_a_picture():
    with pytest.raises(ValueError):
        square_jpeg(b"text")


class Part:
    def __init__(self, msg_id, grouped_id=7):
        self.id, self.grouped_id = msg_id, grouped_id


def collect_album(parts, quiet=0.05, gaps=0.02):
    """Each part reaches Albums in its own task, `gaps` seconds apart, as Telegram's updates do."""
    async def run():
        albums = Albums(quiet)

        async def bring(n, part):
            await asyncio.sleep(n * gaps)
            return await albums.collect(-100, part)
        return await asyncio.gather(*(bring(n, p) for n, p in enumerate(parts)))
    return asyncio.run(run())


def test_album_parts_become_one_post_oldest_first():
    got = collect_album([Part(12), Part(11), Part(13)])
    assert [[m.id for m in r] if r else None for r in got] == [[11, 12, 13], None, None]


def test_album_waits_for_a_part_that_comes_late():
    """The last part 0.12 s after the first: still one album, as the wait restarts with each part."""
    got = collect_album([Part(1), Part(2), Part(3), Part(4), Part(5), Part(6), Part(7)], gaps=0.02)
    assert [m.id for m in got[0]] == [1, 2, 3, 4, 5, 6, 7] and got[1:] == [None] * 6


def test_a_replayed_part_is_kept_once():
    got = collect_album([Part(1), Part(2), Part(1)])
    assert [m.id for m in got[0]] == [1, 2]


def test_two_albums_at_once_stay_apart():
    got = collect_album([Part(1, grouped_id=7), Part(5, grouped_id=8), Part(2, grouped_id=7)])
    assert [[m.id for m in r] if r else None for r in got] == [[1, 2], [5], None]
