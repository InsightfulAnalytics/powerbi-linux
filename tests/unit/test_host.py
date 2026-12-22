# SPDX-License-Identifier: GPL-3.0-or-later
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
from pbi_linux import cli, common, host, platforms

FEDORA = 'ID=fedora\nVERSION_ID=44\n'


def loads(name):
    return object()


def answers(command, **kwargs):
    return SimpleNamespace(returncode=0)


class HostTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.display = self.root / 'wayland-test'
        self.compositor = socket.socket(socket.AF_UNIX)
        self.addCleanup(self.compositor.close)
        self.compositor.bind(str(self.display))

    def inputs(self, **changes):
        """A supported host; each test changes what it is about."""
        inputs = {'environ': {'WAYLAND_DISPLAY': 'wayland-test', 'XDG_RUNTIME_DIR': str(self.root)},
                  'os_release': FEDORA, 'machine': 'x86_64', 'which': lambda tool: '/usr/bin/' + tool,
                  'load': loads, 'run': answers}
        inputs.update(changes)
        return inputs

    def results(self, **changes):
        return {check.name: check for check in host.checks(**self.inputs(**changes))}

    def test_checks_keep_doctor_names_order_and_details(self):
        checks = list(host.checks(**self.inputs()))
        self.assertEqual([c.name for c in checks], ['distribution', 'architecture', 'wayland', 'systemd-run',
                                                    'ntlm_auth', 'cabextract', 'libvulkan.so.1', 'libodbc.so.2',
                                                    'user-service-manager'])
        self.assertTrue(all(c.ok is True for c in checks))
        self.assertEqual([c.detail for c in checks[1:]],
                         ['x86_64', 'Native Wayland session required', 'systemd-run must be installed',
                          'ntlm_auth must be installed', 'cabextract must be installed', 'Host library is available',
                          'Host library is available', 'A working systemd user session is required'])

    def test_failures_report_what_to_do(self):
        def missing(name):
            raise OSError(name)
        checks = self.results(os_release='ID=pop\nVERSION_ID="24.04"\n', machine='aarch64', environ={},
                              which=lambda tool: None, load=missing,
                              run=lambda command, **kwargs: SimpleNamespace(returncode=1))
        self.assertFalse(any(c.ok for c in checks.values()))
        self.assertEqual(checks['distribution'].detail, platforms.status(platforms.release('ID=pop\nVERSION_ID="24.04"'))[1])
        self.assertEqual(checks['architecture'].detail, 'aarch64')
        self.assertEqual(checks['cabextract'].detail, 'cabextract must be installed')
        self.assertEqual(checks['libodbc.so.2'].detail,
                         'Install the project package with DNF, APT or pacman to resolve dependencies')

    def test_missing_ntlm_auth_names_the_distribution_package(self):
        for text, command in ((FEDORA, 'samba-winbind-clients'), ('ID=debian\nVERSION_ID=13', 'apt install winbind'),
                              ('ID=omarchy', 'pacman -S samba')):
            with self.subTest(text=text):
                check = self.results(os_release=text, which=lambda tool: None)['ntlm_auth']
                self.assertFalse(check.ok)
                self.assertIn(command, check.detail)

    def test_a_missing_or_silent_service_manager_is_a_failed_check(self):
        for failure in (FileNotFoundError('systemctl'), subprocess.TimeoutExpired('systemctl', 5)):
            def run(command, **kwargs):
                self.assertEqual(command, ['systemctl', '--user', 'show-environment'])
                raise failure
            with self.subTest(failure=failure):
                self.assertFalse(self.results(run=run)['user-service-manager'].ok)

    def test_wayland_socket_is_found_by_absolute_or_runtime_relative_name(self):
        self.assertTrue(self.results(environ={'WAYLAND_DISPLAY': str(self.display)})['wayland'].ok)
        for environ in ({}, {'WAYLAND_DISPLAY': '', 'XDG_RUNTIME_DIR': str(self.root)},
                        {'WAYLAND_DISPLAY': 'wayland-test'},
                        {'WAYLAND_DISPLAY': 'wayland-other', 'XDG_RUNTIME_DIR': str(self.root)}):
            with self.subTest(environ=environ):
                self.assertFalse(self.results(environ=environ)['wayland'].ok)

    def test_a_regular_file_is_not_a_compositor(self):
        (self.root / 'wayland-file').write_text('')
        environ = {'WAYLAND_DISPLAY': 'wayland-file', 'XDG_RUNTIME_DIR': str(self.root)}
        self.assertFalse(self.results(environ=environ)['wayland'].ok)

    def test_relative_display_is_not_looked_up_in_the_working_directory(self):
        # libwayland refuses a relative WAYLAND_DISPLAY without an absolute XDG_RUNTIME_DIR;
        # an empty one must not turn into the current directory.
        cwd = os.getcwd()
        self.addCleanup(os.chdir, cwd)
        os.chdir(self.root)
        for runtime in ('', 'relative'):
            with self.subTest(runtime=runtime):
                environ = {'WAYLAND_DISPLAY': 'wayland-test', 'XDG_RUNTIME_DIR': runtime}
                self.assertFalse(self.results(environ=environ)['wayland'].ok)

    def test_require_raises_open_messages_in_launch_order(self):
        cases = (({'os_release': 'ID=pop\nVERSION_ID="24.04"\n', 'machine': 'aarch64'},
                  platforms.status(platforms.release('ID=pop\nVERSION_ID="24.04"'))[1]),
                 ({'machine': 'aarch64', 'environ': {}}, 'Only x86_64 is supported'),
                 ({'environ': {}, 'which': lambda tool: None}, 'A native Wayland desktop session is required'),
                 ({'which': lambda tool: None}, platforms.ntlm_help(platforms.release(FEDORA))))
        for changes, message in cases:
            with self.subTest(message=message):
                with self.assertRaises(common.Error) as raised:
                    host.require(**self.inputs(**changes))
                self.assertEqual(str(raised.exception), message)

    def test_require_checks_only_what_a_launch_needs(self):
        asked = []
        def which(tool):
            asked.append(tool)
            return '/usr/bin/' + tool
        def unused(*args, **kwargs):
            self.fail('open does not check libraries or the service manager')
        host.require(**self.inputs(which=which, load=unused, run=unused))
        self.assertEqual(asked, ['ntlm_auth'])

    def test_doctor_reports_maintenance_between_distribution_and_architecture(self):
        fake = lambda names: iter([host.Check(name, True, name) for name in names])
        xdg = {name: str(self.root / name) for name in
               ('XDG_DATA_HOME', 'XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_STATE_HOME', 'XDG_RUNTIME_DIR')}
        with patch.dict(os.environ, xdg), patch.object(cli.host, 'checks', side_effect=fake):
            names = [c['name'] for c in cli.doctor(common.Paths())['checks']]
        self.assertEqual(names[:11], ['distribution', 'maintenance', *host.DOCTOR_CHECKS[1:], 'installation'])


if __name__ == '__main__':
    unittest.main()
