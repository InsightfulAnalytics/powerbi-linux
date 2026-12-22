# SPDX-License-Identifier: GPL-3.0-or-later
from dataclasses import replace
import hashlib
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
from pbi_linux import common, patches, signin
from pbi_linux.wine import Recording


class SignInTests(unittest.TestCase):
    def test_unknown_desktop_is_rejected_before_resource_search(self):
        with self.assertRaisesRegex(common.Error, 'Unsupported Desktop assembly'):
            signin.patch_windows(b'unsupported assembly')

    def test_matching_file_hash_does_not_allow_unknown_script_contents(self):
        source = (b'x' * signin.RESOURCE.marker_offset + signin.RESOURCE.marker + b'unknown script').ljust(
            signin.RESOURCE.size, b' ')
        with self.assertRaisesRegex(common.Error, 'Unsupported email dialog contents'):
            signin.patch_windows(source, hashlib.sha256(source).hexdigest())

    def test_duplicate_resource_name_is_rejected(self):
        source = signin.RESOURCE.marker * 2
        with self.assertRaisesRegex(common.Error, 'Unsupported email dialog resource'):
            signin.patch_windows(source, hashlib.sha256(source).hexdigest())

    def test_hook_lands_before_the_anchor_and_keeps_sizes(self):
        resource = (b'/' * signin.RESOURCE.marker_offset + signin.RESOURCE.marker + b'(function () {\r\n' +
                    signin._COMMENTS[0] + signin._ANCHOR + b'})();\r\n' + signin._COMMENTS[1]).ljust(
            signin.RESOURCE.size, b' ')
        expected = resource.replace(signin._ANCHOR, signin._HOOK + signin._ANCHOR)
        for comment in signin._COMMENTS:
            expected = expected.replace(comment, b'')
        expected = expected.ljust(signin.RESOURCE.size, b' ')
        source = b'PE before' + resource + b'PE after'
        pinned = replace(signin.RESOURCE, original=hashlib.sha256(resource).hexdigest(),
                         patched=hashlib.sha256(expected).hexdigest())
        with patch.object(signin, 'RESOURCE', pinned):
            result = signin.patch_windows(source, hashlib.sha256(source).hexdigest())
            self.assertEqual(result, b'PE before' + expected + b'PE after')
            self.assertTrue(signin.patched(result))
            self.assertFalse(signin.patched(source))
            self.assertEqual(signin.patch_windows(result, hashlib.sha256(result).hexdigest()), result)

    def test_invalid_email_recipe_leaves_all_application_files_untouched(self):
        with tempfile.TemporaryDirectory() as directory:
            prefix = Path(directory)
            app = prefix / 'drive_c/Program Files/Microsoft Power BI Desktop/bin'
            app.mkdir(parents=True)
            originals = {}
            for name in patches.builds.FILES:
                (app / name).write_bytes(('original ' + name).encode())
                originals[name] = common.digest(app / name)
            with patches.builds.override('2.158.1177.0', originals=originals), \
                    patch.object(patches.legacy_html, 'patch_ui', return_value=b'html-patch'):
                with self.assertRaisesRegex(common.Error, 'Unsupported Desktop assembly'):
                    patches.install(Recording(prefix, Path('/runtime')), prefix / 'log')
            for name, sha in originals.items():
                self.assertEqual(common.digest(app / name), sha)
            self.assertEqual(list((prefix / 'powerbi-linux-originals').iterdir()), [])


if __name__ == '__main__':
    unittest.main()
