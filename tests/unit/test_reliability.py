# SPDX-License-Identifier: GPL-3.0-or-later
"""Maintenance, doctor and uninstall behave sensibly when the host or the installation is damaged."""
import io
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
from pbi_linux import assets, cli, common, coordination, desktop, launch, pe_cache, provision
from pbi_linux.wine import Prefix


class ReliabilityTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        environment = patch.dict(os.environ, {name: str(self.root / name) for name in
                                              ('XDG_DATA_HOME', 'XDG_CONFIG_HOME', 'XDG_CACHE_HOME',
                                               'XDG_STATE_HOME', 'XDG_RUNTIME_DIR')})
        environment.start()
        self.addCleanup(environment.stop)
        self.paths = common.Paths()
        self.paths.create()

    def archive(self):
        """A minimal valid runtime archive and its checksum."""
        tree = self.root / 'tree'
        files = {}
        for name in ('bin/wine', 'bin/wineserver', 'bin/winepath', 'helpers/PowerBICompositionManager.dll'):
            file = tree / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(b'runtime ' + name.encode())
            files[name] = common.digest(file)
        common.atomic_json(tree / 'runtime.json', {'schema': 1, 'arch': 'x86_64', 'files': files})
        archive = self.root / 'runtime.tar.xz'
        with tarfile.open(archive, 'w:xz') as tar:
            for item in sorted(tree.rglob('*')):
                tar.add(item, arcname=str(item.relative_to(tree)), recursive=False)
        return archive, common.digest(archive)

    def test_checksums_accept_upper_case_and_surrounding_space(self):
        file = self.root / 'file'
        file.write_bytes(b'content')
        common.check_digest(file, ' ' + common.digest(file).upper() + '\n')
        self.assertEqual(cli.parser().parse_args(['update', '--runtime', 'x', '--runtime-sha256', 'AB' * 32])
                         .runtime_sha256, 'ab' * 32)

    def test_update_replaces_a_damaged_runtime_from_its_verified_archive(self):
        archive, checksum = self.archive()
        runtime = provision.install_runtime(self.paths, archive, checksum.upper())
        self.assertEqual(runtime.name, checksum)
        (runtime / 'bin/wine').write_bytes(b'damaged')
        self.assertEqual(provision.install_runtime(self.paths, archive, checksum), runtime)
        assets.verify_runtime(runtime)
        self.assertEqual([p.name for p in runtime.parent.iterdir()], [checksum])

    def test_a_failed_replacement_keeps_the_damaged_runtime_and_a_damaged_manifest_counts(self):
        archive, checksum = self.archive()
        runtime = provision.install_runtime(self.paths, archive, checksum)
        (runtime / 'runtime.json').write_text('{"schema": 1, "arch": "x86_64"}')
        self.assertFalse(provision.runtime_intact(runtime))
        with patch.object(assets, 'extract_runtime', side_effect=common.Error('disk full')):
            with self.assertRaisesRegex(common.Error, 'disk full'):
                provision.install_runtime(self.paths, archive, checksum)
        self.assertEqual([p.name for p in runtime.parent.iterdir()], [checksum])
        provision.install_runtime(self.paths, archive, checksum)
        self.assertTrue(provision.runtime_intact(runtime))

    def test_doctor_keeps_its_check_names_when_the_desktop_assembly_cannot_be_read(self):
        archive, checksum = self.archive()
        runtime = provision.install_runtime(self.paths, archive, checksum)
        prefix = self.paths.data / 'profiles/fixture'
        prefix.mkdir(parents=True)
        common.atomic_json(self.paths.active, {'schema': 1, 'prefix': str(prefix), 'runtime': str(runtime),
                                               'patches': {}, 'runtime_sha256': checksum,
                                               'powerbi_version': '2.160.1233.0'})
        # No Desktop files exist in the fixture prefix, so reading the assembly raises.
        with patch.object(cli.subprocess, 'run', return_value=SimpleNamespace(returncode=0)), \
             patch.object(provision, 'verified_webview', side_effect=common.Error('no WebView2')), \
             patch.object(cli.legacy_html, 'missing_registrations', return_value=[]):
            names = [c['name'] for c in cli.doctor(self.paths)['checks']]
        for name in ('cache-restore', 'window-frame', 'desktop-instances'):
            self.assertIn(name, names)
        self.assertNotIn('desktop-patches', names)

    def test_repair_refuses_a_damaged_runtime_before_changing_anything(self):
        archive, checksum = self.archive()
        runtime = provision.install_runtime(self.paths, archive, checksum)
        (runtime / 'bin/wineserver').write_bytes(b'damaged')
        prefix = self.paths.data / 'profiles/fixture'
        prefix.mkdir(parents=True)
        common.atomic_json(self.paths.active, {'schema': 1, 'prefix': str(prefix), 'runtime': str(runtime),
                                               'patches': {}, 'runtime_sha256': checksum,
                                               'powerbi_version': '2.160.1233.0'})
        with patch.object(coordination, 'busy', return_value=False), patch.object(provision, 'configure') as configure:
            with self.assertRaisesRegex(common.Error, 'Run pbi-linux update'):
                provision.maintain(self.paths, SimpleNamespace(command='repair'))
        configure.assert_not_called()
        self.assertFalse(self.paths.maintenance.exists())

    def test_failed_menu_integration_does_not_block_launch(self):
        archive, checksum = self.archive()
        runtime = provision.install_runtime(self.paths, archive, checksum)
        prefix = self.paths.data / 'profiles/fixture'
        prefix.mkdir(parents=True)
        common.atomic_json(self.paths.active, {'schema': 1, 'prefix': str(prefix), 'runtime': str(runtime),
                                               'patches': {}, 'runtime_sha256': checksum,
                                               'powerbi_version': '2.160.1233.0'})
        failure = subprocess.CalledProcessError(1, 'update-desktop-database')
        with patch.object(coordination, 'busy', return_value=False), patch.object(provision, 'run'), \
             patch.object(provision, 'configure', return_value={}), patch.object(Prefix, 'stop_server'), \
             patch.object(provision, 'verified_webview'), patch.object(pe_cache, 'prepare'), \
             patch.object(desktop, 'integrate', side_effect=failure), \
             patch('sys.stderr', new_callable=io.StringIO) as stderr, patch('sys.stdout', new_callable=io.StringIO):
            provision.maintain(self.paths, SimpleNamespace(command='repair'))
        self.assertFalse(self.paths.maintenance.exists())
        self.assertIn('menu entry', stderr.getvalue())

    def test_doctor_reports_a_missing_service_manager_instead_of_crashing(self):
        for failure in (FileNotFoundError('systemctl'), subprocess.TimeoutExpired('systemctl', 5)):
            with patch.object(cli.subprocess, 'run', side_effect=failure):
                result = cli.doctor(self.paths)
            check = next(c for c in result['checks'] if c['name'] == 'user-service-manager')
            self.assertFalse(check['ok'])

    def test_stop_waits_on_a_busy_lock_by_type_not_by_message(self):
        attempts = []

        @__import__('contextlib').contextmanager
        def lock(name='maintenance', wait=0):
            attempts.append(wait)
            raise common.LockBusy(name)
            yield
        with patch.object(self.paths, 'lock', side_effect=lock), patch.object(coordination, 'starting', return_value=False):
            with self.assertRaisesRegex(common.Error, 'repair or update is still running'):
                launch.stop(self.paths)
        self.assertEqual(attempts, [5])

    def test_purge_also_removes_logs_and_a_stale_maintenance_marker(self):
        common.atomic_json(self.paths.maintenance, {'status': 'failed'})
        with patch.object(coordination, 'busy', return_value=False), patch.object(desktop, 'remove'), \
             patch('sys.stdout', new_callable=io.StringIO):
            self.assertEqual(cli.main(['uninstall', '--purge']), 0)
        for directory in (self.paths.data, self.paths.cache, self.paths.config, self.paths.state):
            self.assertFalse(directory.exists(), directory)

    def test_purge_keeps_held_locks_that_live_in_the_state_directory(self):
        with patch.dict(os.environ, {'XDG_RUNTIME_DIR': ''}):
            paths = common.Paths()
        paths.create()
        (paths.state / 'session.log').write_text('log')
        with patch.object(cli, 'Paths', return_value=paths), patch.object(coordination, 'busy', return_value=False), \
             patch.object(desktop, 'remove'), patch('sys.stdout', new_callable=io.StringIO):
            self.assertEqual(cli.main(['uninstall', '--purge']), 0)
        self.assertFalse((paths.state / 'session.log').exists())
        self.assertTrue(paths.session.is_dir())


if __name__ == '__main__':
    unittest.main()
