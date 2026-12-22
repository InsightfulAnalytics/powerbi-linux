# SPDX-License-Identifier: GPL-3.0-or-later
"""Golden doctor output for the checks of the installed, patched Desktop files."""
import contextlib
from dataclasses import replace
import hashlib
import os
from pathlib import Path
import struct
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
from pbi_linux import (autorecovery, cli, common, dialog_serializers, options_show, patches, signin, text_pickers,
                       tooltips)
from pbi_linux.installation import BIN

WINDOWS = 'Microsoft.PowerBI.Client.Windows.dll'
UI = 'Microsoft.Mashup.Client.UI.dll'
# Where each resource sits in Desktop's assemblies: marker, marker offset, size, .NET length prefix.
SIGNIN = (b'var EnterEmailDialog;\r\n', 565, 3577, False)
RECOVERY = (b'var AutoRecoveryKeepOrDeleteDialog;\r\n', 689, 2290, False)
FLOATING = (b'var KoFloatingDialog = /** @class */ (function () {\r\n', 62, 8049, True)
DROPFORM = (b'var DropForm;\r\n(function (DropForm) {\r\n', 186, 2652, True)
OPTIONS = (b'var KoOptionsDialog;\r\n(function (KoOptionsDialog) {\r\n', 513, 2296, True)


def region(layout, filler=b'patched'):
    marker, offset, size, prefixed = layout
    body = (b'/' * offset + marker + filler).ljust(size, b' ')
    return (struct.pack('<I', size) if prefixed else b'') + body, hashlib.sha256(body).hexdigest()


@contextlib.contextmanager
def pinned(signin_sha, recovery_sha, floating_sha, dropform_sha, options_sha):
    """Take the synthetic resources as the patched ones."""
    floating, dropform = dialog_serializers.SERIALIZERS
    serializers = (floating._replace(resource=replace(floating.resource, patched=floating_sha)),
                   dropform._replace(resource=replace(dropform.resource, patched=dropform_sha)))
    with patch.object(signin, 'RESOURCE', replace(signin.RESOURCE, patched=signin_sha)), \
            patch.object(autorecovery, 'RESOURCE', replace(autorecovery.RESOURCE, patched=recovery_sha)), \
            patch.object(dialog_serializers, 'SERIALIZERS', serializers), \
            patch.object(options_show, 'RESOURCE', replace(options_show.RESOURCE, patched=options_sha)):
        yield


class DoctorResourceTests(unittest.TestCase):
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
        self.runtime.mkdir(parents=True)
        self.bin = self.prefix / BIN
        (self.bin / 'WebView2Resources/minerva').mkdir(parents=True)

    def install(self, options_filler=b'patched', unreadable=(), version='2.160.1151.0'):
        """Write the patched files, record them and return the pinned resource hashes."""
        signin_bytes, signin_sha = region(SIGNIN)
        recovery_bytes, recovery_sha = region(RECOVERY)
        floating_bytes, floating_sha = region(FLOATING)
        dropform_bytes, dropform_sha = region(DROPFORM)
        options_bytes, options_sha = region(OPTIONS)
        if options_filler != b'patched':
            options_bytes = region(OPTIONS, options_filler)[0]
        files = {
            WINDOWS: b'MZ' + signin_bytes + b'IL' + recovery_bytes + b'PowerBICacheCompatibility PowerBIWindowFrame',
            UI: b'MZ' + floating_bytes + b'IL' + dropform_bytes + b'IL' + options_bytes,
            patches.CACHE_COMPAT: b'cache', patches.WINDOW_FRAME: b'frame', patches.DESKTOP_CONFIG: b'config',
            text_pickers.DOCUMENT: b'picker',
        }
        recorded = {}
        for name, data in files.items():
            if name in unreadable:
                (self.bin / name).mkdir()
                continue
            (self.bin / name).write_bytes(data)
            if name != WINDOWS:
                recorded[name] = common.digest(self.bin / name)
        common.atomic_json(self.paths.active, {'schema': 1, 'prefix': str(self.prefix), 'runtime': str(self.runtime),
                                               'patches': recorded, 'runtime_sha256': 'a' * 64,
                                               'powerbi_version': version})
        return (signin_sha, recovery_sha, floating_sha, dropform_sha, options_sha), recorded

    def doctor(self, hashes, recorded):
        with pinned(*hashes), \
                patch.object(cli.assets, 'verify_runtime', return_value={'version': '1'}), \
                patch.object(cli.provision, 'settings', return_value={}), \
                patch.object(cli.subprocess, 'run', return_value=SimpleNamespace(returncode=0)), \
                patch.object(cli.connectors, 'status', return_value={'state': 'absent', 'verified': False,
                                                                     'detail': 'No connector'}), \
                patch.object(cli.provision, 'verified_webview', side_effect=common.Error('no WebView2')), \
                patch.object(cli.legacy_html, 'missing_registrations', return_value=[]), \
                patch.object(cli.patches, 'ui_patched_hash', return_value=recorded.get(UI, 'b' * 64)), \
                patch.object(tooltips, 'PATCHED_SHA256', recorded.get(text_pickers.DOCUMENT)):
            checks = cli.doctor(self.paths)['checks']
        names = [check['name'] for check in checks]
        return [(c['name'], c['ok'], c['detail']) for c in checks[names.index('integrity'):]]

    def head(self):
        return [('integrity', True, 'Runtime and installed patches verified'),
                ('webview2', False, 'no WebView2; close Desktop and run pbi-linux repair')]

    def test_all_patched(self):
        self.assertEqual(self.doctor(*self.install()), self.head() + [
            ('legacy-html', True, 'Wine HTML registrations, credential dialog, source list, permissions serializer '
                                  'and Options layout/selection/native resize patches are present'),
            ('sign-in-dialog', True, 'Email dialog serializer patch is present'),
            ('cache-restore', True, 'Linguistic JSON normalization is present'),
            ('window-frame', True, 'Custom client frame and transparent resize zones are present'),
            ('desktop-instances', True, 'A Desktop started by Desktop loads the compatibility manager'),
            ('dialog-serializers', True, 'Legacy dialogs serialize their view model without the .NET host'),
            ('options-dialog', True, 'The Options dialog fades in when its page is ready'),
            ('auto-recovery-dialog', True, 'Auto recovery dialog serializer patch is present'),
            ('text-pickers', True, 'In-page font and size selectors are present'),
            ('tooltips', True, 'In-page HTML/SVG title tooltips are present; rich data tooltips retain original handlers'),
        ])

    def test_a_build_without_verified_dialogs_reports_only_the_sign_in_dialog(self):
        from pbi_linux import builds
        version = next(v for v, build in builds.BUILDS.items() if not build.dialogs_verified)
        names = [name for name, ok, detail in self.doctor(*self.install(version=version))]
        self.assertNotIn('dialog-serializers', names)
        self.assertNotIn('options-dialog', names)
        self.assertNotIn('auto-recovery-dialog', names)
        self.assertLess(names.index('sign-in-dialog'), names.index('cache-restore'))

    def test_one_resource_not_patched(self):
        checks = dict((name, (ok, detail)) for name, ok, detail in self.doctor(*self.install(b'original')))
        self.assertEqual(checks['options-dialog'],
                         (False, 'Options opens as an empty frame; close Desktop and run pbi-linux repair'))
        self.assertEqual([name for name, (ok, _) in checks.items() if not ok], ['webview2', 'options-dialog'])

    def test_a_resource_that_cannot_be_found(self):
        hashes, recorded = self.install()
        data = (self.bin / WINDOWS).read_bytes()
        (self.bin / WINDOWS).write_bytes(data.replace(RECOVERY[0], RECOVERY[0].upper()))
        checks = dict((name, (ok, detail)) for name, ok, detail in self.doctor(hashes, recorded))
        self.assertEqual(checks['auto-recovery-dialog'],
                         (False, 'Unsupported Auto recovery dialog resource; no patch produced'))
        self.assertEqual([name for name, (ok, _) in checks.items() if not ok], ['webview2', 'auto-recovery-dialog'])

    def test_unreadable_assemblies(self):
        windows, ui = (str(self.bin / name) for name in (WINDOWS, UI))
        unreadable = "[Errno 21] Is a directory: '" + windows + "'"
        self.assertEqual(self.doctor(*self.install(unreadable=(WINDOWS, UI))), self.head() + [
            ('legacy-html', False, 'Legacy HTML assembly patch is missing or outdated; close Desktop and run pbi-linux repair'),
            ('sign-in-dialog', False, unreadable),
            ('cache-restore', False, unreadable),
            ('window-frame', False, unreadable),
            ('desktop-instances', False, unreadable),
            ('dialog-serializers', False, "[Errno 21] Is a directory: '" + ui + "'"),
            ('options-dialog', False, "[Errno 21] Is a directory: '" + ui + "'"),
            ('auto-recovery-dialog', False, unreadable),
            ('text-pickers', True, 'In-page font and size selectors are present'),
            ('tooltips', True, 'In-page HTML/SVG title tooltips are present; rich data tooltips retain original handlers'),
        ])


if __name__ == '__main__':
    unittest.main()
