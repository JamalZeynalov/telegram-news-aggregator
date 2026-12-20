import io

import pytest
from PIL import Image

from telegram_io import post_link, square_jpeg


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
