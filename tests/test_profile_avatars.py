"""Profile pictures are stored locally, bounded and scoped to their profile."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.db import Database
from src.profile_avatars import (
    BUILTINS, CUSTOM_PREFIX, MAX_INPUT, GdkPixbuf, ImageLoader, avatar_texture, import_picture,
    read_builtins, recent_pictures,
)


class ProfileAvatarTests(unittest.TestCase):
    def test_builtin_assets_and_custom_persist_through_backup(self) -> None:
        assets = read_builtins()
        self.assertEqual(assets.keys(), BUILTINS.keys())
        for name in assets:
            texture = avatar_texture(name, assets)
            self.assertIsNotNone(texture)
            self.assertEqual((texture.get_width(), texture.get_height()), (160, 160))
        self.assertIsNone(avatar_texture("photo:bad&&", assets))

        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            path = directory / "local.jpg"
            path.write_bytes(assets["fox"])
            pixels = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, 160, 200)
            pixels.fill(0x3030B0FF)
            with patch.object(ImageLoader, "_decode", return_value=pixels):
                value = import_picture(path)
            self.assertTrue(value.startswith(CUSTOM_PREFIX))
            custom = avatar_texture(value, assets)
            self.assertEqual((custom.get_width(), custom.get_height()), (128, 128))
            db = Database(directory / "cinema.db")
            first, = db.initialize()
            second = db.add_profile("Other")
            db.set_profile_avatar(first.id, value)
            backup = db.backup()
            db.set_profile_avatar(first.id, "fox")
            primary, other = db.restore(backup)
            self.assertEqual(primary.avatar, value)
            self.assertEqual(primary.color, first.color)
            self.assertEqual((other.id, other.avatar), (second.id, ""))

    def test_picker_filters_non_images_and_import_rejects_large_files(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            invalid = directory / "data.txt"
            invalid.write_bytes(b"not an image")
            large = directory / "large.png"
            with large.open("wb") as stream:
                stream.truncate(MAX_INPUT + 1)
            photo = directory / "fox.jpg"
            photo.write_bytes(read_builtins()["fox"])
            os.mkfifo(directory / "pipe.png")
            self.assertEqual(recent_pictures((directory,)), [photo])
            with self.assertRaisesRegex(ValueError, "JPEG, PNG or WebP"):
                import_picture(invalid)
            with self.assertRaisesRegex(ValueError, "smaller than"):
                import_picture(large)
            with self.assertRaisesRegex(ValueError, "regular image"):
                import_picture(directory / "pipe.png")
