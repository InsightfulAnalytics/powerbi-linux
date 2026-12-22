# SPDX-License-Identifier: GPL-3.0-or-later
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
from pbi_linux import builds, cli, common, launch, pe_cache
from pbi_linux.installation import BIN, Installation, desktop_version

SRC = Path(__file__).resolve().parents[2] / 'src/pbi_linux'


class InstallationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        env = patch.dict(os.environ, {name: str(self.root / name) for name in
                         ('XDG_DATA_HOME', 'XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_STATE_HOME', 'XDG_RUNTIME_DIR')})
        env.start()
        self.addCleanup(env.stop)
        self.paths = common.Paths()
        self.prefix = self.paths.data / 'profiles/fixture'
        self.runtime = self.paths.data / 'runtimes/fixture'
        self.prefix.mkdir(parents=True)
        self.runtime.mkdir(parents=True)

    def record(self, **changes):
        metadata = {'schema': 1, 'prefix': str(self.prefix), 'runtime': str(self.runtime),
                    'patches': {}, 'runtime_sha256': 'a' * 64, **changes}
        common.atomic_json(self.paths.active, metadata)
        return Installation.load(self.paths)

    def test_load_reads_every_recorded_field(self):
        installed = self.record(patches={'a.dll': 'b' * 64}, powerbi_version='2.160.1233.0',
                                recipe_id='powerbi-2.160.1233.0')
        self.assertEqual((installed.prefix, installed.runtime), (self.prefix, self.runtime))
        self.assertEqual(dict(installed.patches), {'a.dll': 'b' * 64})
        self.assertEqual(installed.runtime_sha256, 'a' * 64)
        self.assertEqual((installed.powerbi_version, installed.recipe_id), ('2.160.1233.0', 'powerbi-2.160.1233.0'))
        # The first releases recorded no Desktop version or recipe.
        self.assertIsNone(self.record().powerbi_version)
        self.assertIsNone(self.record().recipe_id)

    def test_record_is_read_only(self):
        installed = self.record(patches={'a.dll': 'b' * 64})
        with self.assertRaises(TypeError):
            installed.patches['a.dll'] = 'c' * 64
        with self.assertRaises(AttributeError):
            installed.prefix = Path('/elsewhere')

    def test_paths_outside_the_managed_data_directory_are_refused(self):
        outside = self.root / 'outside'
        outside.mkdir()
        escape = self.paths.data / 'profiles/escape'
        escape.symlink_to(outside, target_is_directory=True)
        for changes in ({'prefix': str(outside)}, {'runtime': str(outside)}, {'prefix': 'profiles/fixture'},
                        {'prefix': str(escape)}, {'prefix': str(self.runtime)}, {'runtime': str(self.prefix)}):
            with self.assertRaisesRegex(common.Error, 'Invalid managed installation path'):
                self.record(**changes)

    def test_missing_or_damaged_metadata_is_refused(self):
        with self.assertRaisesRegex(common.Error, 'Cannot read metadata'):
            Installation.load(self.paths)
        self.paths.active.write_text('{broken')
        with self.assertRaisesRegex(common.Error, 'Cannot read metadata'):
            Installation.load(self.paths)
        for key in ('prefix', 'runtime', 'patches', 'runtime_sha256'):
            self.record()
            metadata = common.read_json(self.paths.active)
            del metadata[key]
            self.paths.active.write_text(json.dumps(metadata))
            with self.assertRaisesRegex(common.Error, 'Cannot read metadata'):
                Installation.load(self.paths)

    def test_derived_paths(self):
        installed = self.record()
        self.assertEqual(installed.bin, self.prefix / BIN)
        self.assertEqual(installed.pe_cache, self.paths.cache / 'pe' / 'fixture')

    def test_desktop_version_is_recorded_else_the_runtime_s_else_the_first_build(self):
        self.assertEqual(self.record(powerbi_version='2.160.1233.0').desktop_version(), '2.160.1233.0')
        installed = self.record()
        common.atomic_json(self.runtime / 'runtime.json', {'sources': {'powerbi': {'version': '2.159.883.0'}}})
        self.assertEqual(installed.desktop_version(), '2.159.883.0')
        other = self.paths.data / 'runtimes/other'
        common.atomic_json(other / 'runtime.json', {'sources': {}})
        self.assertEqual(desktop_version(None, other), builds.FALLBACK)
        (self.runtime / 'runtime.json').unlink()
        with self.assertRaisesRegex(common.Error, 'Cannot read metadata'):
            installed.desktop_version()

    def test_verify_patches_checks_every_recorded_hash(self):
        app = self.prefix / BIN
        app.mkdir(parents=True)
        (app / 'one.dll').write_bytes(b'one')
        (app / 'two.dll').write_bytes(b'two')
        hashes = {'one.dll': common.digest(app / 'one.dll'), 'two.dll': common.digest(app / 'two.dll')}
        installed = self.record(patches=hashes)
        installed.verify_patches()
        (app / 'two.dll').write_bytes(b'tampered')
        with self.assertRaisesRegex(common.ChecksumError, r'Checksum verification failed: two\.dll'):
            installed.verify_patches()
        (app / 'two.dll').unlink()
        with self.assertRaises(FileNotFoundError):
            installed.verify_patches()

    def test_doctor_and_launch_refuse_a_changed_patched_file(self):
        app = self.prefix / BIN
        app.mkdir(parents=True)
        (app / 'one.dll').write_bytes(b'tampered')
        installed = self.record(patches={'one.dll': 'b' * 64}, powerbi_version='2.160.1233.0')
        with patch.object(cli.assets, 'verify_runtime', return_value={'version': '1'}), \
             patch.object(cli.provision, 'settings', return_value={}), \
             patch.object(cli.subprocess, 'run', return_value=SimpleNamespace(returncode=0)):
            checks = cli.doctor(self.paths)['checks']
        self.assertIn({'name': 'integrity', 'ok': False, 'detail': 'Checksum verification failed: one.dll'}, checks)
        with patch.object(launch, 'settings', return_value=launch.resources.DEFAULTS), \
             patch.object(launch, 'verified_webview', return_value=self.prefix / 'edge.dll'), \
             patch.object(pe_cache, 'refresh', return_value=False), patch('sys.stderr'):
            with self.assertRaisesRegex(common.ChecksumError, 'one.dll'):
                launch.environment(self.paths, installed)

    def test_doctor_reports_metadata_that_is_not_an_object(self):
        self.paths.active.write_text('[]')
        with patch.object(cli.subprocess, 'run', return_value=SimpleNamespace(returncode=0)):
            checks = cli.doctor(self.paths)['checks']
        self.assertIn({'name': 'integrity', 'ok': False, 'detail': 'Cannot read metadata: ' + str(self.paths.active)},
                      checks)

    def test_damaged_metadata_is_an_error_callers_handle(self):
        good = {'prefix': str(self.prefix), 'runtime': str(self.runtime), 'patches': {}, 'runtime_sha256': 'a' * 64}
        for damaged in ([], {}, {**good, 'patches': None}, {**good, 'prefix': 5},
                        {k: v for k, v in good.items() if k != 'runtime_sha256'}):
            common.atomic_json(self.paths.active, damaged)
            with self.subTest(damaged=damaged), self.assertRaisesRegex(common.Error, 'Cannot read metadata'):
                Installation.load(self.paths)

    def test_only_the_record_reads_active_json(self):
        for file in SRC.glob('*.py'):
            for match in re.finditer(r'\.active\b(?!\()(.{0,12})', file.read_text()):
                if file.name in ('common.py', 'installation.py'):
                    continue
                self.assertRegex(match.group(1), r'^\.(exists|is_file)\(\)|^, \{', file.name)


if __name__ == '__main__':
    unittest.main()
