# SPDX-License-Identifier: GPL-3.0-or-later
"""The Wine prefix seam starts exactly the commands the modules built by hand before it."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
from pbi_linux import common, legacy_html, patches, provision, wine
from pbi_linux.wine import Prefix, Recording

PREFIX = Path('/data/profiles/abc')
RUNTIME = Path('/data/runtimes/def')
WINE = '/data/runtimes/def/bin/wine'
CSC = r'C:\windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe'


def executed(run):
    """(argv as strings, keyword arguments) of each call to a patched common.run."""
    return [([str(x) for x in call.args[0]], call.kwargs) for call in run.call_args_list]


class PrefixTests(unittest.TestCase):
    def test_paths(self):
        prefix = Prefix(str(PREFIX), str(RUNTIME))
        self.assertEqual(prefix.wine, RUNTIME / 'bin/wine')
        self.assertEqual(prefix.wineserver, RUNTIME / 'bin/wineserver')
        self.assertEqual(prefix.winepath, RUNTIME / 'bin/winepath')
        self.assertEqual(prefix.bin, PREFIX / 'drive_c/Program Files/Microsoft Power BI Desktop/bin')
        self.assertEqual(wine.COMPILER, CSC)

    def test_windows_path_keeps_every_character_but_the_separator(self):
        self.assertEqual(wine.windows_path(Path("/home/u/My Reports/a&b, 'c' ü.pbix")),
                         "Z:\\home\\u\\My Reports\\a&b, 'c' ü.pbix")
        self.assertEqual(wine.windows_path('/opt/x'), 'Z:\\opt\\x')

    def test_maintenance_env(self):
        inherited = {'HOME': '/home/u', 'PATH': '/usr/bin', 'DISPLAY': ':0', 'XAUTHORITY': 'x',
                     'WINELOADER': 'a', 'WINESERVER': 'b', 'WINEDLLPATH': 'c', 'WINEARCH': 'win32',
                     'PBI_DIAGNOSTICS': '1', 'COMPlus_x': '1', 'APPDOMAIN_MANAGER_ASM': 'm',
                     'WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS': '--remote-debugging-port=1',
                     'WINEPREFIX': '/elsewhere', 'WINEDEBUG': '+all'}
        with patch.dict(os.environ, inherited, clear=True):
            env = Prefix(PREFIX, RUNTIME).env()
        self.assertEqual(env, {'HOME': '/home/u', 'PATH': '/usr/bin', 'WINEPREFIX': str(PREFIX),
                               'WINEDEBUG': '-all',
                               'WINEDLLOVERRIDES': 'winemenubuilder.exe=d;msxml3,msxml6,msxml6r=b',
                               'LIB_ODBC_DRIVER_MANAGER': 'libodbc.so.2'})

    def test_registry_add_and_query(self):
        env, log = {'WINEPREFIX': str(PREFIX)}, Path('/state/setup.log')
        with patch.object(wine, 'run', return_value='output') as run:
            Prefix(PREFIX, RUNTIME).reg_add(env, r'HKCU\Software\Wine\Drivers', 'Graphics', 'REG_SZ', 'wayland', log)
            self.assertEqual(Prefix(PREFIX, RUNTIME).reg_query(env, r'HKCR\PROTOCOLS\Handler\about', 'CLSID'), 'output')
        self.assertEqual(executed(run), [
            ([WINE, 'reg.exe', 'add', r'HKCU\Software\Wine\Drivers', '/v', 'Graphics', '/t', 'REG_SZ',
              '/d', 'wayland', '/f'], {'env': env, 'log': log}),
            ([WINE, 'reg.exe', 'query', r'HKCR\PROTOCOLS\Handler\about', '/v', 'CLSID'], {'env': env})])
        # Setup's stages leave the type to reg.exe's REG_SZ default.
        self.assertEqual([str(x) for x in Prefix(PREFIX, RUNTIME).reg_add_command(
            r'HKCU\Software\Wine\DllOverrides', 'mscoree', None, 'native')],
            [WINE, 'reg.exe', 'add', r'HKCU\Software\Wine\DllOverrides', '/v', 'mscoree', '/d', 'native', '/f'])

    def test_server_stop(self):
        env, log = {'WINEPREFIX': str(PREFIX)}, Path('/state/maintenance.log')
        with patch.object(wine.subprocess, 'run') as kill, patch.object(wine, 'run') as wait:
            Prefix(PREFIX, RUNTIME).stop_server(env, log)
        kill.assert_called_once_with(['/data/runtimes/def/bin/wineserver', '-k'], env=env, capture_output=True,
                                     timeout=10)
        self.assertEqual(executed(wait), [(['/data/runtimes/def/bin/wineserver', '-w'],
                                          {'env': env, 'timeout': 30, 'log': log})])

    def test_a_server_that_ignores_kill_does_not_hang_the_stop(self):
        hung = wine.subprocess.TimeoutExpired(['wineserver', '-k'], 10)
        with patch.object(wine.subprocess, 'run', side_effect=hung), patch.object(wine, 'run') as wait:
            Prefix(PREFIX, RUNTIME).stop_server({}, None)
        wait.assert_called_once()  # -w still runs and reports a server that will not stop

    def test_a_failed_stop_never_hides_the_error_that_ended_the_step(self):
        stop_failed = common.Error('Command could not complete: wineserver')
        prefix = Recording(PREFIX, RUNTIME, respond=lambda argv, **options: (_ for _ in ()).throw(stop_failed)
                           if argv[-1] == '-w' else None)
        with self.assertRaisesRegex(common.Error, 'configure failed'):
            with provision.stopping_wine(prefix, {}, None):
                raise common.Error('configure failed')
        with self.assertRaisesRegex(common.Error, 'wineserver'):
            with provision.stopping_wine(prefix, {}, None):
                pass  # After a successful step, a failed stop is still reported.
        ok = Recording(PREFIX, RUNTIME)
        with provision.stopping_wine(ok, {}, None):
            pass
        self.assertEqual([argv[-1] for argv in ok.commands()], ['-k', '-w'])

    def test_compile(self):
        with tempfile.TemporaryDirectory() as directory:
            helpers, env, log = Path(directory), {'WINEPREFIX': str(PREFIX)}, Path('/state/setup.log')
            key = helpers / 'stubs.snk'
            with patch.object(wine, 'run') as run:
                patches.build_window_frame(helpers, Prefix(PREFIX, RUNTIME), env, log, key)
        self.assertEqual(executed(run), [
            ([WINE, CSC, '/nologo', '/optimize+', '/target:library', '/r:System.Windows.Forms.dll',
              '/r:System.Drawing.dll', r'/out:unsigned\PowerBIWindowFrame.dll', 'PowerBIWindowFrame.cs'],
             {'env': env, 'cwd': helpers, 'log': log}),
            ([WINE, CSC, '/nologo', '/optimize+', '/r:dnlib.dll', '/out:PatchWindowFrame.exe', 'PatchWindowFrame.cs'],
             {'env': env, 'cwd': helpers, 'log': log}),
            ([WINE, str(helpers / 'PatchWindowFrame.exe'), '--sign-helper',
              'Z:' + str(helpers / 'unsigned/PowerBIWindowFrame.dll').replace('/', '\\'),
              'Z:' + str(helpers / 'PowerBIWindowFrame.dll').replace('/', '\\'),
              'Z:' + str(key).replace('/', '\\')], {'env': env, 'log': log})])

    def test_setup_stages(self):
        env = {'WINEPREFIX': str(PREFIX), 'WINEDLLOVERRIDES': 'winemenubuilder.exe=d;msxml3,msxml6,msxml6r=b'}
        inputs = PREFIX / 'drive_c/powerbi-linux-inputs'
        gecko = {'x86': Path('/cache/downloads/gecko 32.msi'), 'x86_64': Path('/cache/downloads/gecko-64.msi')}
        stages = {name: ([str(x) for x in command], stage_env)
                  for name, command, stage_env in provision.setup_stages(Prefix(PREFIX, RUNTIME), env, inputs, gecko)}
        self.assertEqual(list(stages), ['wineboot', 'wayland', 'win7', 'dotnet40', 'dotnet40-install-key',
                                        'dotnet40-version-key', 'mscoree', 'dotnet48', 'win10', 'gecko-x86',
                                        'gecko-x86_64', 'powerbi'])
        self.assertEqual(stages['gecko-x86'], ([WINE, 'msiexec.exe', '/i', 'Z:\\cache\\downloads\\gecko 32.msi', '/qn'], env))
        self.assertEqual(stages['gecko-x86_64'][0], [WINE, 'msiexec.exe', '/i', 'Z:\\cache\\downloads\\gecko-64.msi', '/qn'])
        self.assertEqual(stages['wayland'][0], [WINE, 'reg.exe', 'add', r'HKCU\Software\Wine\Drivers', '/v', 'Graphics',
                                                '/d', 'wayland', '/f'])
        self.assertEqual(stages['dotnet40-install-key'][0], [
            WINE, 'reg.exe', 'add', r'HKLM\Software\Microsoft\NET Framework Setup\NDP\v4\Full', '/v', 'Install',
            '/t', 'REG_DWORD', '/d', '1', '/f'])
        self.assertEqual(stages['wineboot'], ([WINE, 'wineboot.exe', '-u'],
                                              dict(env, WINEDLLOVERRIDES='winemenubuilder.exe=d;mscoree,mshtml=')))
        self.assertEqual(stages['dotnet48'], ([WINE, str(inputs / 'dotnet48.exe'), '/q', '/norestart'],
                                              dict(env, WINEDLLOVERRIDES='winemenubuilder.exe=d;fusion=b;mscoree=n;msxml3,msxml6,msxml6r=b')))


class ConfigureTests(unittest.TestCase):
    """provision.configure against the recording prefix: no patched internals for Wine."""

    def test_registry_writes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            variables = {name: str(root / name) for name in
                         ('XDG_DATA_HOME', 'XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_STATE_HOME', 'XDG_RUNTIME_DIR')}
            with patch.dict(os.environ, variables):
                paths = common.Paths()
            prefix = root / 'prefix'
            (prefix / 'drive_c/windows').mkdir(parents=True)
            fonts = root / 'selawik.zip'
            with zipfile.ZipFile(fonts, 'w') as archive:
                archive.writestr('selawk.ttf', b'font')

            def registry(argv, **options):
                if argv[1:3] == ['reg.exe', 'query']:
                    return 'CLSID    REG_SZ    ' + legacy_html.REGISTRATIONS[argv[3][len('HKCR\\'):]]
            recording = Recording(prefix, root / 'runtime', respond=registry)
            log = root / 'setup.log'
            with patch.object(provision, 'webview_config', return_value={}), \
                    patch.object(provision.assets, 'download', return_value=fonts), \
                    patch.object(provision.font_files, 'install',
                                 side_effect=lambda prefix, register: register('Segoe UI (TrueType)', 'segoeui.ttf')), \
                    patch.object(provision.font_files, 'install_metric_copies'), \
                    patch.object(provision.font_files, 'sans_standard_font'), \
                    patch.object(provision.patches, 'install', return_value={'a.dll': 'b' * 64}) as install:
                self.assertEqual(provision.configure(recording, paths, log), {'a.dll': 'b' * 64})
        install.assert_called_once_with(recording, log)
        added = [(argv[3], argv[5], argv[7], argv[9]) for argv in recording.commands() if argv[1:3] == ['reg.exe', 'add']]
        self.assertEqual(added[:3], [(r'HKCU\Software\Wine\DllOverrides', 'winemenubuilder.exe', 'REG_SZ', ''),
                                     (r'HKCU\Software\Wine\Drivers', 'Graphics', 'REG_SZ', 'wayland'),
                                     (r'HKCU\Software\Wine\AppDefaults\msedgewebview2.exe', 'Version', 'REG_SZ', 'win7')])
        self.assertIn((r'HKLM\Software\Microsoft\Microsoft Power BI Desktop', 'DisableUpdateNotification',
                       'REG_DWORD', '1'), added)
        self.assertIn((r'HKLM\Software\Microsoft\Windows NT\CurrentVersion\Fonts', 'Segoe UI (TrueType)',
                       'REG_SZ', 'segoeui.ttf'), added)
        self.assertEqual(sum(key == r'HKCU\Software\Wine\Fonts\Replacements' for key, *_ in added), 10)
        # Every registry write runs in this prefix's maintenance environment and logs to setup.log.
        for argv, options in recording.calls:
            if argv[1:3] == ['reg.exe', 'add']:
                self.assertEqual(options['log'], log)
                self.assertEqual(options['env']['WINEPREFIX'], str(prefix))
                self.assertEqual(options['env']['WINEDEBUG'], '-all')
        # mshtml is registered, then confirmed, before the first registry write.
        self.assertEqual([argv[1] for argv in recording.commands()[:3]],
                         [r'C:\windows\system32\regsvr32.exe', r'C:\windows\syswow64\regsvr32.exe', 'reg.exe'])


if __name__ == '__main__':
    unittest.main()
