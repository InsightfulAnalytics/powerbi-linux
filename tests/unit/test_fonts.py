# SPDX-License-Identifier: GPL-3.0-or-later
import hashlib
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
from pbi_linux import common, fonts


def synthetic_font(weight=400):
    """A minimal TrueType file shaped like Desktop's: empty family name, copyright kept."""
    head = bytearray(54)
    struct.pack_into('>IIII', head, 0, 0x00010000, 0x00010000, 0x12345678, 0x5F0F3CF5)
    struct.pack_into('>H', head, fonts.HEAD_MAC_STYLE, 0)
    os2 = bytearray(78)
    struct.pack_into('>HH', os2, 0, 3, 500)
    struct.pack_into('>H', os2, 4, weight)
    struct.pack_into('>H', os2, fonts.OS2_FSSELECTION, 0b1000000 | 0b10000000)  # REGULAR | USE_TYPO_METRICS
    records = {(3, 1, 0x409, 0): 'Synthetic copyright'.encode('utf-16-be'),
               (3, 1, 0x409, 1): b'',
               (3, 1, 0x409, 4): 'Synthetic Face'.encode('utf-16-be'),
               (1, 0, 0, 4): b'Synthetic Face'}
    tables = {b'head': bytes(head), b'OS/2': bytes(os2), b'name': fonts.build_names(records),
              b'glyf': b'\x01\x02\x03', b'DSIG': b'\0\0\0\1\0\0\0\0'}
    return fonts.write_font(0x00010000, tables)


def names(data):
    _, tables = fonts.read_tables(data)
    return {key[3]: value.decode('utf-16-be') for key, value in fonts.read_names(tables[b'name']).items()
            if key[:3] == (3, 1, 0x409)}


def file_checksum(data):
    data += b'\0' * (-len(data) % 4)
    return sum(struct.unpack('>%dI' % (len(data) // 4), data)) & 0xFFFFFFFF


class RenameTests(unittest.TestCase):
    def test_extra_weights_join_the_segoe_ui_family(self):
        data = fonts.rename(synthetic_font(600), 'Segoe UI Semibold', 'Regular', 'Semibold',
                            'Segoe UI Semibold', 'SegoeUI-Semibold')
        found = names(data)
        self.assertEqual(found[1], 'Segoe UI Semibold')
        self.assertEqual(found[2], 'Regular')
        self.assertEqual(found[4], 'Segoe UI Semibold')
        self.assertEqual(found[6], 'SegoeUI-Semibold')
        self.assertEqual(found[16], 'Segoe UI')
        self.assertEqual(found[17], 'Semibold')
        self.assertEqual(found[0], 'Synthetic copyright')

    def test_bold_is_a_style_of_segoe_ui(self):
        data = fonts.rename(synthetic_font(700), 'Segoe UI', 'Bold', None, 'Segoe UI Bold', 'SegoeUI-Bold')
        found = names(data)
        self.assertEqual((found[1], found[2]), ('Segoe UI', 'Bold'))
        self.assertNotIn(16, found)
        _, tables = fonts.read_tables(data)
        selection = struct.unpack_from('>H', tables[b'OS/2'], fonts.OS2_FSSELECTION)[0]
        self.assertEqual(selection & 0b1100001, 0b100000)
        self.assertEqual(selection & 0b10000000, 0b10000000)  # unrelated bits kept
        self.assertEqual(struct.unpack_from('>H', tables[b'head'], fonts.HEAD_MAC_STYLE)[0], 1)

    def test_checksums_are_valid_and_the_stale_signature_is_dropped(self):
        data = fonts.rename(synthetic_font(), 'Segoe UI', 'Regular', None, 'Segoe UI', 'SegoeUI')
        self.assertEqual(file_checksum(data), 0xB1B0AFBA)
        count = struct.unpack_from('>H', data, 4)[0]
        tags = []
        for i in range(count):
            tag, checksum, offset, length = struct.unpack_from('>4sIII', data, 12 + 16 * i)
            tags.append(tag)
            self.assertEqual(offset % 4, 0)
            if tag != b'head':
                self.assertEqual(checksum, fonts._checksum(data[offset:offset + length]))
        self.assertEqual(tags, sorted(tags))
        self.assertNotIn(b'DSIG', tags)
        self.assertIn(b'glyf', tags)

    def test_damaged_fonts_are_refused(self):
        good = synthetic_font()
        for data in (good[:20], b'OTTO' + good[4:], b'\0\1\0\0' + b'\0' * 8):
            with self.assertRaises(common.Error):
                fonts.rename(data, 'Segoe UI', 'Regular', None, 'Segoe UI', 'SegoeUI')


class InstallTests(unittest.TestCase):
    def bundle(self, root):
        folder = Path(root) / fonts.BUNDLE
        folder.mkdir(parents=True)
        known = {}
        for source, *_ in fonts.FACES:
            data = synthetic_font()
            (folder / source).write_bytes(data)
            known[source] = hashlib.sha256(data).hexdigest()
        return folder, known

    def test_known_sources_are_installed_and_registered_with_windows_names(self):
        with tempfile.TemporaryDirectory() as root:
            _, known = self.bundle(root)
            registered = []
            with mock.patch.dict(fonts.KNOWN_SOURCES, known):
                self.assertTrue(fonts.install(root, lambda value, target: registered.append((value, target))))
            self.assertEqual(registered, [(value, target) for _, target, value, *_ in fonts.FACES])
            installed = sorted(p.name for p in (Path(root) / fonts.FONTS).iterdir())
            self.assertEqual(installed, sorted(target for _, target, *_ in fonts.FACES))
            self.assertEqual(names((Path(root) / fonts.FONTS / 'seguisb.ttf').read_bytes())[16], 'Segoe UI')

    def test_unknown_or_missing_sources_change_nothing(self):
        for damage in ('unknown', 'missing'):
            with self.subTest(damage), tempfile.TemporaryDirectory() as root:
                folder, known = self.bundle(root)
                victim = folder / fonts.FACES[3][0]
                if damage == 'unknown':
                    victim.write_bytes(victim.read_bytes() + b'\0')
                else:
                    victim.unlink()
                registered = []
                with mock.patch.dict(fonts.KNOWN_SOURCES, known):
                    self.assertFalse(fonts.install(root, lambda *args: registered.append(args)))
                self.assertEqual(registered, [])
                self.assertFalse((Path(root) / fonts.FONTS).exists())

    def test_shipped_checksums_cover_every_face(self):
        self.assertEqual(set(fonts.KNOWN_SOURCES), {source for source, *_ in fonts.FACES})


if __name__ == '__main__':
    unittest.main()
