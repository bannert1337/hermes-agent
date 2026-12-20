"""Tests for Matrix gallery message handling (dm.filament.gallery)."""
import time
import types
from unittest.mock import AsyncMock, MagicMock

import pytest

from gateway.config import PlatformConfig
from gateway.platforms.event import MessageType


def _make_adapter():
    """Create a MatrixAdapter with mocked config."""
    from plugins.platforms.matrix.adapter import MatrixAdapter
    config = PlatformConfig(
        enabled=True,
        token="syt_test_token",
        extra={
            "homeserver": "https://matrix.example.org",
            "user_id": "@bot:example.org",
        },
    )
    return MatrixAdapter(config)


class TestMatrixGalleryMessages:
    """Sable/Filament multi-attachment events (msgtype dm.filament.gallery, files in itemtypes[])."""

    ROOM = "!room:example.org"
    SENDER = "@alice:example.org"

    def setup_method(self):
        self.adapter = _make_adapter()
        self.adapter._client = MagicMock()
        self.adapter._is_dm_room = AsyncMock(return_value=True)
        self.adapter._get_display_name = AsyncMock(return_value="Alice")
        self.adapter._background_read_receipt = MagicMock()
        self.adapter._is_allowed_matrix_room_event = AsyncMock(return_value=True)
        self.adapter._startup_ts = 0
        self.cached = []

        async def fake_cache(url, event_id, encrypted_file, msg_type, media_type, is_voice, body):
            path = f"/cache/{body}"
            self.cached.append((url, bool(encrypted_file), msg_type, media_type, body))
            return path

        self.adapter._download_and_cache_media = fake_cache
        self.captured = []

        async def capture(msg_event):
            self.captured.append(msg_event)

        self.adapter.handle_message = capture

    @staticmethod
    def _item(name, mimetype, size, mxc, itemtype="m.file", encrypted=True):
        item = {"itemtype": itemtype, "filename": name, "body": name, "info": {"mimetype": mimetype, "size": size}}
        if encrypted:
            item["file"] = {"v": "v2", "url": mxc, "iv": "iv", "hashes": {"sha256": "h"},
                            "key": {"k": "k", "alg": "A256CTR"}}
        else:
            item["url"] = mxc
        return item

    def _event(self, content, event_id="$gallery1"):
        return types.SimpleNamespace(room_id=self.ROOM, sender=self.SENDER, event_id=event_id,
                                     server_timestamp=int(time.time() * 1000), content=content)

    @pytest.mark.asyncio
    async def test_gallery_of_two_files_becomes_one_event_with_both_documents(self):
        content = {
            "msgtype": "dm.filament.gallery",
            "body": "[a.html: file]\n[b.html: file]",
            "itemtypes": [
                self._item("a.html", "text/html", 100, "mxc://example/a"),
                self._item("b.html", "text/html", 200, "mxc://example/b"),
            ],
        }
        await self.adapter._on_room_message(self._event(content))

        assert len(self.captured) == 1
        ev = self.captured[0]
        assert ev.media_urls == ["/cache/a.html", "/cache/b.html"]
        assert ev.media_types == ["text/html", "text/html"]
        assert ev.message_type == MessageType.DOCUMENT
        assert ev.text == ""  # the auto-generated "[name: file]" list is not user text
        assert [c[1] for c in self.cached] == [True, True]  # encrypted items decrypted

    @pytest.mark.asyncio
    async def test_gallery_keeps_a_real_caption(self):
        content = {
            "msgtype": "dm.filament.gallery",
            "body": "[a.png: image]\nschau dir die an",
            "itemtypes": [self._item("a.png", "image/png", 10, "mxc://example/a", itemtype="m.image")],
        }
        await self.adapter._on_room_message(self._event(content, "$gallery2"))

        assert len(self.captured) == 1
        assert self.captured[0].text == "schau dir die an"
        assert self.captured[0].message_type == MessageType.PHOTO

    @pytest.mark.asyncio
    async def test_gallery_skips_oversized_and_non_mxc_items_but_keeps_the_rest(self):
        self.adapter._max_media_bytes = 150
        content = {
            "msgtype": "dm.filament.gallery",
            "body": "",
            "itemtypes": [
                self._item("ok.html", "text/html", 100, "mxc://example/ok"),
                self._item("big.html", "text/html", 999, "mxc://example/big"),
                self._item("evil.html", "text/html", 10, "https://evil.example/x", encrypted=False),
            ],
        }
        await self.adapter._on_room_message(self._event(content, "$gallery3"))

        assert len(self.captured) == 1
        assert self.captured[0].media_urls == ["/cache/ok.html"]

    @pytest.mark.asyncio
    async def test_unknown_msgtype_is_logged_not_silently_dropped(self, caplog):
        content = {"msgtype": "org.example.weird", "body": "hi"}
        with caplog.at_level("INFO"):
            await self.adapter._on_room_message(self._event(content, "$weird1"))

        assert self.captured == []
        assert any("org.example.weird" in r.getMessage() for r in caplog.records)
