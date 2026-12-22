# SPDX-License-Identifier: GPL-3.0-or-later
import hashlib
from pathlib import Path
import struct
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
from pbi_linux import common, splice

MARKER = b'var Dialog;\r\n'
BODY = (b'// header\r\n' + MARKER + b'    old();\r\n').ljust(64, b' ')
OUTPUT = (b'// header\r\n' + MARKER + b'    new();\r\n').ljust(64, b' ')


def resource(**changes):
    fields = dict(name='test dialog', marker=MARKER, marker_offset=11, size=64,
                  original=hashlib.sha256(BODY).hexdigest(), patched=hashlib.sha256(OUTPUT).hexdigest())
    return splice.Resource(**{**fields, **changes})


def assembly(body, size=64):
    return b'MZ' + struct.pack('<I', size) + body + b'IL'


def transform(data):
    splice.once(data, b'old();')
    return data.rstrip(b' ').replace(b'old();', b'new();')


class SpliceTests(unittest.TestCase):
    def test_patch_splices_the_padded_output_in_place(self):
        source = assembly(BODY)
        result = resource().patch(source, transform)
        self.assertEqual(result, assembly(OUTPUT))
        self.assertEqual(resource().locate(source), 6)
        self.assertEqual(resource().hash(result), hashlib.sha256(OUTPUT).hexdigest())
        self.assertTrue(resource().applied(result))
        self.assertFalse(resource().applied(source))
        # Already patched input comes back unchanged without calling the transform.
        self.assertIs(resource().patch(result, None), result)

    def test_missing_or_duplicate_marker(self):
        for source in (b'MZ nothing', assembly(BODY) + MARKER):
            with self.assertRaisesRegex(common.Error, '^Unsupported test dialog resource; no patch produced$'):
                resource().locate(source)

    def test_offsets_outside_the_file_or_a_wrong_length_prefix(self):
        for source, prefixed in ((BODY[11:], True), (BODY[11:], False), (assembly(BODY)[:-3], True),
                                 (assembly(BODY, size=65), True), (b'MZ' + BODY, True)):
            with self.subTest(source=source[:8], prefixed=prefixed):
                with self.assertRaisesRegex(common.Error, '^Invalid test dialog resource offset$'):
                    resource(prefixed=prefixed).locate(source)
        # Without a length prefix, a resource at the very start of the file is found.
        self.assertEqual(resource(prefixed=False).locate(BODY), 0)

    def test_unknown_contents(self):
        with self.assertRaisesRegex(common.Error, '^Unsupported test dialog contents; no patch produced$'):
            resource().patch(assembly(BODY.replace(b'header', b'Header')), transform)

    def test_unexpected_script(self):
        def missing(data):
            splice.once(data, b'absent')
        with self.assertRaisesRegex(common.Error, '^Unexpected test dialog script; no patch produced$'):
            resource().patch(assembly(BODY), missing)

    def test_growth_is_refused(self):
        with self.assertRaisesRegex(common.Error, '^Test dialog patch exceeds its resource$'):
            resource().patch(assembly(BODY), lambda data: data + b'x')

    def test_unexpected_output(self):
        with self.assertRaisesRegex(common.Error, '^Unexpected test dialog patch output$'):
            resource(patched='0' * 64).patch(assembly(BODY), transform)

    def test_once(self):
        splice.once(b'a b', b'a', b'b')
        for data in (b'a', b'a a b'):
            with self.assertRaises(splice.Unexpected):
                splice.once(data, b'a', b'b')


if __name__ == '__main__':
    unittest.main()
