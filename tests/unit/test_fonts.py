# SPDX-License-Identifier: GPL-3.0-or-later
import hashlib
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
from pbi_linux import common, fonts


def synthetic_font(weight=400, family=''):
    """A minimal TrueType file shaped like Desktop's: empty family name, copyright kept."""
    head = bytearray(54)
    struct.pack_into('>IIII', head, 0, 0x00010000, 0x00010000, 0x12345678, 0x5F0F3CF5)
    struct.pack_into('>H', head, fonts.HEAD_MAC_STYLE, 0)
    os2 = bytearray(78)
    struct.pack_into('>HH', os2, 0, 3, 500)
    struct.pack_into('>H', os2, 4, weight)
    struct.pack_into('>H', os2, fonts.OS2_FSSELECTION, 0b1000000 | 0b10000000)  # REGULAR | USE_TYPO_METRICS
    records = {(3, 1, 0x409, 0): 'Synthetic copyright'.encode('utf-16-be'),
               (3, 1, 0x409, 1): family.encode('utf-16-be'),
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
        data = fonts.rename(synthetic_font(600), 'Segoe UI Semibold', 'Regular', ('Segoe UI', 'Semibold'),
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

    def test_italic_styles_set_the_italic_bits(self):
        for subfamily, selection_bits, mac_style in (('Italic', 0b1, 2), ('Bold Italic', 0b100001, 3)):
            with self.subTest(subfamily):
                data = fonts.rename(synthetic_font(), 'Courier New', subfamily, None,
                                    'Courier New ' + subfamily, 'CourierNewPS-ItalicMT', origin='Liberation Mono')
                _, tables = fonts.read_tables(data)
                selection = struct.unpack_from('>H', tables[b'OS/2'], fonts.OS2_FSSELECTION)[0]
                self.assertEqual(selection & 0b1100001, selection_bits)
                self.assertEqual(struct.unpack_from('>H', tables[b'head'], fonts.HEAD_MAC_STYLE)[0], mac_style)
                self.assertEqual(names(data)[3], 'Courier New ' + subfamily + '; local copy from Liberation Mono')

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

    def test_existing_segoe_and_symlink_are_preserved_on_repair(self):
        with tempfile.TemporaryDirectory() as root:
            _, known = self.bundle(root)
            directory = Path(root) / fonts.FONTS
            directory.mkdir(parents=True)
            original = synthetic_font(family='Segoe UI')
            existing = directory / 'segoeui.ttf'
            existing.write_bytes(original)
            linked = directory / 'segoeuib.ttf'
            linked.symlink_to(directory / 'absent-font')
            with mock.patch.dict(fonts.KNOWN_SOURCES, known):
                for _ in range(2):
                    registered = []
                    fonts.install(root, lambda value, target: registered.append(target))
                    self.assertEqual(registered, [face[1] for face in fonts.FACES[2:]])
            self.assertEqual(existing.read_bytes(), original)
            self.assertTrue(linked.is_symlink())
            self.assertFalse(linked.exists())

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


class MetricCopyTests(unittest.TestCase):
    """Arial, Times New Roman and Courier New from the host's Liberation fonts."""

    def host(self, root, skip=(), family_of=None):
        folder = Path(root) / 'host'
        folder.mkdir(exist_ok=True)
        files = {}
        for windows, (liberation, stem, *_) in fonts.METRIC_FAMILIES.items():
            files[liberation] = []
            for style, (suffix, *_) in fonts.METRIC_STYLES.items():
                name = stem + '-' + suffix + '.ttf'
                if name in skip:
                    continue
                path = folder / name
                path.write_bytes(synthetic_font(family=(family_of or {}).get(name, liberation)))
                files[liberation].append(path)
        return lambda family: files.get(family, [])

    def test_each_family_is_copied_under_windows_names(self):
        with tempfile.TemporaryDirectory() as root:
            copies = {target: (value, data) for target, value, data in fonts.metric_copies(self.host(root))}
            self.assertEqual(len(copies), 12)
            value, data = copies['timesbi.ttf']
            self.assertEqual(value, 'Times New Roman Bold Italic (TrueType)')
            found = names(data)
            self.assertEqual((found[1], found[2], found[4], found[6]),
                             ('Times New Roman', 'Bold Italic', 'Times New Roman Bold Italic',
                              'TimesNewRomanPS-BoldItalicMT'))
            self.assertEqual(names(copies['cour.ttf'][1])[1], 'Courier New')
            self.assertFalse([v for k, v in found.items() if k in fonts.RENAMED_IDS and 'Liberation' in v])
            self.assertEqual(copies['arial.ttf'][0], 'Arial (TrueType)')

    def test_a_family_missing_a_style_or_with_a_foreign_file_is_skipped(self):
        with tempfile.TemporaryDirectory() as root:
            find = self.host(root, skip={'LiberationSerif-Italic.ttf'},
                             family_of={'LiberationMono-Bold.ttf': 'Some Other Mono'})
            targets = {target for target, *_ in fonts.metric_copies(find)}
            self.assertEqual(targets, {'arial.ttf', 'arialbd.ttf', 'ariali.ttf', 'arialbi.ttf'})

    def test_no_host_fonts_change_nothing(self):
        with tempfile.TemporaryDirectory() as root:
            registered = []
            self.assertEqual(fonts.install_metric_copies(root, lambda *a: registered.append(a), lambda f: []), [])
            self.assertEqual(registered, [])
            self.assertFalse((Path(root) / fonts.FONTS).exists())

    def test_a_real_windows_font_is_kept_and_own_copies_are_refreshed(self):
        with tempfile.TemporaryDirectory() as root:
            find = self.host(root)
            folder = Path(root) / fonts.FONTS
            folder.mkdir(parents=True)
            real = synthetic_font(family='Arial')
            (folder / 'arial.ttf').write_bytes(real)
            registered = []
            written = fonts.install_metric_copies(root, lambda value, target: registered.append(target), find)
            self.assertNotIn('arial.ttf', written)
            self.assertNotIn('arial.ttf', registered)
            self.assertEqual((folder / 'arial.ttf').read_bytes(), real)
            self.assertEqual(len(written), 11)
            self.assertEqual(sorted(registered), sorted(written))
            (folder / 'times.ttf').write_bytes(b'stale')
            again = fonts.install_metric_copies(root, lambda *a: None, find)
            self.assertNotIn('times.ttf', again)  # unreadable: not ours to replace
            (folder / 'cour.ttf').write_bytes(fonts.metric_copies(find)[-1][2])
            self.assertIn('cour.ttf', fonts.install_metric_copies(root, lambda *a: None, find))

    def test_fontconfig_failure_means_no_files(self):
        with mock.patch('subprocess.run', side_effect=OSError):
            self.assertEqual(fonts.host_font_files('Liberation Sans'), [])


class StandardFontTests(unittest.TestCase):
    def preferences(self, root, user='tim'):
        return Path(root) / 'drive_c/users' / user / fonts.WEBVIEW_PREFERENCES

    def test_arial_becomes_the_standard_font_and_other_settings_stay(self):
        with tempfile.TemporaryDirectory() as root:
            path = self.preferences(root)
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps({'intl': {'accept_languages': 'en-AU'}, 'webkit': {'webprefs': {'x': 1}}}))
            (Path(root) / 'drive_c/users/Public').mkdir()
            self.assertEqual(fonts.sans_standard_font(root), [path])
            data = json.loads(path.read_text())
            self.assertEqual(data['webkit']['webprefs']['fonts']['standard']['Zyyy'], 'Arial')
            self.assertEqual(data['webkit']['webprefs']['x'], 1)
            self.assertEqual(data['intl'], {'accept_languages': 'en-AU'})
            self.assertFalse(self.preferences(root, 'Public').exists())

    def test_a_new_profile_starts_with_it(self):
        with tempfile.TemporaryDirectory() as root:
            (Path(root) / 'drive_c/users/tim').mkdir(parents=True)
            fonts.sans_standard_font(root)
            self.assertEqual(json.loads(self.preferences(root).read_text()),
                             {'webkit': {'webprefs': {'fonts': {'standard': {'Zyyy': 'Arial'}}}}})

    def test_a_chosen_font_or_an_unreadable_file_is_left_alone(self):
        for content in (json.dumps({'webkit': {'webprefs': {'fonts': {'standard': {'Zyyy': 'Georgia'}}}}}),
                        '{not json', json.dumps(['list']), json.dumps({'webkit': 'odd'})):
            with self.subTest(content), tempfile.TemporaryDirectory() as root:
                path = self.preferences(root)
                path.parent.mkdir(parents=True)
                path.write_text(content)
                self.assertEqual(fonts.sans_standard_font(root), [])
                self.assertEqual(path.read_text(), content)


if __name__ == '__main__':
    unittest.main()
