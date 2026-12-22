# SPDX-License-Identifier: GPL-3.0-or-later
import ast
import io
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src'))
from pbi_linux import common, coordination


class MaintenanceTests(unittest.TestCase):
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

    def hold(self, name, seconds):
        """Hold a lock in another thread; returns once it is held."""
        held = threading.Event()
        def holder():
            with self.paths.lock(name):
                held.set()
                time.sleep(seconds)
        thread = threading.Thread(target=holder)
        thread.start()
        self.addCleanup(thread.join)
        self.assertTrue(held.wait(5))

    def test_an_idle_installation_runs_its_maintenance_under_the_lock(self):
        with coordination.maintenance(self.paths):
            with self.assertRaises(coordination.LockBusy):
                with self.paths.lock(coordination.MAINTENANCE):
                    self.fail('Acquired the maintenance lock maintenance holds')
        with self.paths.lock(coordination.MAINTENANCE):
            pass

    def test_a_held_lock_refuses_at_once_without_checking_wine(self):
        with self.paths.lock(coordination.MAINTENANCE), patch.object(coordination, 'busy') as busy:
            with self.assertRaisesRegex(coordination.LockBusy, 'Another maintenance operation is running'):
                with coordination.maintenance(self.paths):
                    self.fail('Maintenance ran beside another holder')
        busy.assert_not_called()

    def test_running_wine_refuses_with_the_stop_hint(self):
        wine = self.paths.data / 'runtimes/test/bin/wine-preloader'
        wine.parent.mkdir(parents=True)
        # A copy, so /proc/PID/exe points into the managed runtime.
        wine.write_bytes(Path('/usr/bin/sleep').read_bytes())
        wine.chmod(0o755)
        process = subprocess.Popen([str(wine), '30'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   env=dict(os.environ, WINEPREFIX=str(self.paths.data / 'profiles/test')))
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        deadline = time.monotonic() + 5
        while not common.busy(self.paths) and time.monotonic() < deadline:
            time.sleep(.05)
        with self.assertRaises(common.Error) as raised:
            with coordination.maintenance(self.paths):
                self.fail('Maintenance ran beside Wine')
        self.assertEqual(str(raised.exception),
                         'Close all managed Power BI windows before maintenance. If Power BI is stuck, '
                         'run pbi-linux stop to force it to quit (unsaved changes are lost)')
        # The refusal released the lock.
        with self.paths.lock(coordination.MAINTENANCE):
            pass

    def test_a_closing_session_is_waited_for(self):
        self.hold(coordination.SESSION, .3)
        started = time.monotonic()
        with patch('sys.stderr', new_callable=io.StringIO) as stderr, coordination.maintenance(self.paths):
            self.assertGreaterEqual(time.monotonic() - started, .2)
        self.assertIn('Power BI is closing; waiting up to 20 seconds', stderr.getvalue())

    def test_an_idle_installation_does_not_announce_a_wait(self):
        with patch('sys.stderr', new_callable=io.StringIO) as stderr, coordination.maintenance(self.paths):
            pass
        self.assertEqual(stderr.getvalue(), '')

    def test_wine_helpers_of_a_closing_session_are_waited_out(self):
        # The last window closed: Wine's helpers run until the broker stops its
        # server and releases the session lock. Maintenance then runs.
        released = threading.Event()
        held = threading.Event()
        def broker():
            with self.paths.lock(coordination.SESSION):
                held.set()
                time.sleep(.3)
            released.set()
        thread = threading.Thread(target=broker)
        thread.start()
        self.addCleanup(thread.join)
        self.assertTrue(held.wait(5))
        with patch.object(coordination, 'desktop_open', return_value=False), \
                patch.object(coordination, 'busy', side_effect=lambda paths: not released.is_set()), \
                patch('sys.stderr', new_callable=io.StringIO):
            with coordination.maintenance(self.paths):
                self.assertTrue(released.is_set())

    def test_an_open_desktop_is_refused_at_once(self):
        with self.paths.lock(coordination.SESSION), \
                patch.object(coordination, 'desktop_open', return_value=True), \
                patch.object(coordination, 'wait_for_closing_session') as wait:
            with self.assertRaisesRegex(common.Error, 'Close all managed Power BI windows'):
                with coordination.maintenance(self.paths):
                    self.fail('Maintenance ran beside Desktop')
        wait.assert_not_called()

    def test_a_session_that_does_not_close_is_refused_kindly(self):
        with self.paths.lock(coordination.SESSION), patch.object(coordination, 'SESSION_WAIT', .2), \
                patch('sys.stderr', new_callable=io.StringIO):
            with self.assertRaisesRegex(common.Error, 'still closing.*pbi-linux stop'):
                with coordination.maintenance(self.paths):
                    self.fail('Maintenance ran beside a closing session')

    def test_wine_left_by_the_closed_session_is_still_refused(self):
        with patch.object(coordination, 'busy', return_value=True):
            with self.assertRaisesRegex(common.Error, 'Close all managed Power BI windows'):
                with coordination.maintenance(self.paths):
                    self.fail('Maintenance ran beside Wine')

    def test_starting_means_a_session_start_holds_the_launch_lock(self):
        self.assertFalse(coordination.starting(self.paths))
        with self.paths.lock(coordination.LAUNCH):
            self.assertTrue(coordination.starting(self.paths))

    def test_budgets_cover_a_whole_session_start(self):
        # open holds the launch lock through a closing session, a start and its answer.
        self.assertEqual(coordination.LAUNCH_WAIT, coordination.SESSION_WAIT + coordination.START_WAIT + 20)


class SourceTests(unittest.TestCase):
    def test_lock_names_and_the_idle_check_live_in_coordination(self):
        for file in [*(ROOT / 'src/pbi_linux').glob('*.py'), *(ROOT / 'tools').glob('*.py')]:
            if file.name in ('common.py', 'coordination.py'):
                continue
            text = file.read_text()
            with self.subTest(file=file.name):
                self.assertNotRegex(text, r"\.lock\(\s*['\"]")
                self.assertNotRegex(text, r'\bidle\(paths\)')

    def test_provision_does_not_import_launch(self):
        tree = ast.parse((ROOT / 'src/pbi_linux/provision.py').read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                names = [node.module or ''] + [alias.name for alias in node.names]
                self.assertFalse(any(re.fullmatch(r'(\.?|pbi_linux\.)?launch', name) for name in names), names)


if __name__ == '__main__':
    unittest.main()
