# SPDX-License-Identifier: GPL-3.0-or-later
"""Verified per-user provisioning and explicit in-place maintenance."""
import contextlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import uuid
import zipfile
from . import assets, builds, coordination, fonts as font_files, patches, pe_cache, webview, resources
from .common import Error, checksum as normalized_checksum, atomic_json, check_digest, digest, read_json, run
from .installation import BIN, Installation, desktop_version, pe_cache_dir  # BIN re-exported for tools and tests
from .wine import Prefix, windows_path

FLAGS = resources.BASE_BROWSER_FLAGS


def resource_root():
    override = os.environ.get('PBI_LINUX_RESOURCE_DIR')
    return Path(override) if override else Path(__file__).resolve().parents[2]


def settings(paths):
    return resources.load(paths)


def webview_config(runtime=None):
    if runtime is not None:
        return read_json(Path(runtime)/'runtime.json')['sources']['webview2']
    return read_json(resource_root()/'runtime/sources.lock.json')['webview2']


def verified_webview(prefix, runtime=None):
    expected=webview_config(runtime)
    if expected.get('distribution')=='fixed':
        directory=webview.folder(prefix,expected)
        if not directory.is_dir():
            raise Error('Fixed WebView2 runtime is not provisioned; run repair')
        return webview.verify(directory,expected)
    source=pe_cache.webview(prefix)
    if source.parent.name != expected['runtime_version']:
        raise Error('Unvalidated WebView2 version: '+source.parent.name+'; expected '+expected['runtime_version'])
    check_digest(source,expected['runtime_dll_sha256'])
    check_digest(source.with_name('msedgewebview2.exe'),expected['runtime_exe_sha256'])
    return source


def active(paths):
    """The validated Installation record of this user's active installation."""
    return Installation.load(paths)


def install_runtime(paths, archive, checksum):
    archive = Path(archive).resolve()
    check_digest(archive, checksum)
    name = normalized_checksum(checksum)
    destination = paths.data / 'runtimes' / name
    if destination.exists():
        if runtime_intact(destination):
            return destination
        # A damaged copy (a full disk, a failing drive, a stray edit) would fail
        # every later update with this archive; the verified archive replaces it.
        # Callers hold the maintenance lock with no session running.
    pending = destination.with_name('.' + name + '-' + uuid.uuid4().hex)
    damaged = destination.with_name('.' + name + '-damaged-' + uuid.uuid4().hex)
    try:
        assets.extract_runtime(archive, pending)
        # The damaged copy stays until its replacement is complete.
        if destination.exists():
            os.replace(destination, damaged)
        os.replace(pending, destination)
    finally:
        for leftover in (pending, damaged):
            if leftover.exists():
                shutil.rmtree(leftover, ignore_errors=True)
    return destination


def runtime_intact(runtime):
    """True when every runtime file matches its manifest; a damaged manifest is damage too."""
    try:
        assets.verify_runtime(runtime)
        return True
    except (Error, OSError, KeyError, TypeError, AttributeError, ValueError):
        return False


@contextlib.contextmanager
def stopping_wine(wine, env, log):
    """Stop the prefix's Wine server when the block ends.

    A stop that fails after the block already failed must not replace the
    block's own error: that is the one the user and the log need.
    """
    try:
        yield
    except BaseException:
        with contextlib.suppress(Error):
            wine.stop_server(env, log)
        raise
    wine.stop_server(env, log)


def configure(wine, paths, log):
    """Registry, WebView2, fonts and patches of one prefix (a wine.Prefix)."""
    from . import legacy_html
    prefix, runtime = wine.prefix, wine.runtime
    env = wine.env()
    env['WINEDLLOVERRIDES'] = 'winemenubuilder.exe=d;msxml3,msxml6,msxml6r=b'
    legacy_html.register(wine, log)
    wine.reg_add(env, r'HKCU\Software\Wine\DllOverrides', 'winemenubuilder.exe', 'REG_SZ', '', log)
    wine.reg_add(env, r'HKCU\Software\Wine\Drivers', 'Graphics', 'REG_SZ', 'wayland', log)
    wine.reg_add(env, r'HKCU\Software\Wine\AppDefaults\msedgewebview2.exe', 'Version', 'REG_SZ', 'win7', log)
    # Links Desktop opens start the browser outside the session; see open-url.
    # winebrowser splits this list at commas, falls back to the next entry and
    # parses each one as a Windows command line, so a path with spaces is quoted.
    opener = Path(__file__).resolve().parent / 'open-url'
    if not any(c in str(opener) for c in ',"'):
        wine.reg_add(env, r'HKCU\Software\Wine\WineBrowser', 'Browsers', 'REG_SZ',
                     '"' + str(opener) + '",xdg-open', log)
    wine.reg_add(env, r'HKCU\Software\Microsoft\Avalon.Graphics', 'DisableHWAcceleration', 'REG_DWORD', '1', log)
    # Desktop's documented policy: validated releases are managed by this project.
    wine.reg_add(env, r'HKLM\Software\Microsoft\Microsoft Power BI Desktop',
                 'DisableUpdateNotification', 'REG_DWORD', '1', log)
    wine.reg_add(env, r'HKLM\Software\Policies\Microsoft\Edge\WebView2\AdditionalBrowserArguments',
                 'PBIDesktop.exe', 'REG_SZ', resources.browser_flags(settings(paths)), log)
    browser=webview_config(runtime)
    if browser.get('distribution')=='fixed':
        try:
            source=webview.verify(webview.folder(prefix,browser),browser)
        except (Error, OSError):
            payload=assets.download(browser['url'],browser['sha256'],paths.cache/'downloads')
            source=webview.install(prefix,payload,browser,log)
        fixed_path='C:\\powerbi-linux-webview\\'+source.parent.name
        wine.reg_add(env,r'HKLM\Software\Policies\Microsoft\Edge\WebView2\BrowserExecutableFolder',
                     '*','REG_SZ',fixed_path,log)
    system32 = prefix/'drive_c/windows/system32'
    for file in (runtime/'dxvk').glob('*.dll'):
        shutil.copy2(file, system32/file.name)
    config = read_json(resource_root()/'runtime/sources.lock.json')
    archive = assets.download(config['selawik']['url'], config['selawik']['sha256'], paths.cache/'downloads')
    fonts = prefix/'drive_c/windows/Fonts'
    fonts.mkdir(exist_ok=True)
    shutil.copy2(resource_root()/'LICENSES/Selawik.txt', fonts/'Selawik-LICENSE.txt')
    with zipfile.ZipFile(archive) as zip_file:
        for name in zip_file.namelist():
            if name.lower().endswith('.ttf'):
                (fonts/Path(name).name).write_bytes(zip_file.read(name))
    replacements = {'Segoe UI':'Selawik', 'Segoe UI Semibold':'Selawik Semibold',
                    'Segoe UI Light':'Selawik Light', 'Segoe UI Semilight':'Selawik Semilight',
                    'Tahoma':'Selawik', 'MS Shell Dlg':'Selawik', 'MS Shell Dlg 2':'Selawik',
                    'MS Sans Serif':'Selawik', 'Microsoft Sans Serif':'Selawik',
                    # GDI. WebView2 ignores replacements for the families it asks for by name,
                    # but takes this one as its last resort.
                    'Arial':'Liberation Sans'}
    for name, face in replacements.items():
        wine.reg_add(env, r'HKCU\Software\Wine\Fonts\Replacements', name, 'REG_SZ', face, log)
    # A replacement only applies while its family is missing, so Desktop's own
    # Segoe UI, once registered, takes over from Selawik in GDI and DirectWrite.
    def register_font(value, target):
        wine.reg_add(env, font_files.FONTS_KEY, value, 'REG_SZ', target, log)
    font_files.install(prefix, register_font)
    font_files.install_metric_copies(prefix, register_font)
    font_files.sans_standard_font(prefix)
    # LOGFONTW fields: height, width, escapement, orientation, weight; byte flags; face.
    import struct
    face = 'Selawik'.encode('utf-16-le').ljust(64, b'\0')
    for name in ('MessageFont', 'StatusFont', 'CaptionFont', 'SmCaptionFont', 'MenuFont', 'IconFont'):
        raw = struct.pack('<5i8B', -12, 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 0, 0) + face
        wine.reg_add(env, r'HKCU\Control Panel\Desktop\WindowMetrics', name, 'REG_BINARY', raw.hex(), log)
    return patches.install(wine, log)


def activate(paths, prefix, runtime, hashes, runtime_sha, powerbi_version=None):
    version = powerbi_version or desktop_version(None, runtime)
    atomic_json(paths.active, {'schema':1, 'prefix':str(prefix), 'runtime':str(runtime),
                              'runtime_sha256':runtime_sha, 'patches':hashes,
                              'installed_at':time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
                              'powerbi_version':version, 'recipe_id':'powerbi-' + version})
    atomic_json(paths.settings, settings(paths))
    # Old snapshot directories are user data and are not deleted automatically.
    paths.previous.unlink(missing_ok=True)


def require_recipe(installation, runtime):
    """Refuse a foreign Desktop recipe before changing a profile; None for a new installation."""
    recorded = desktop_version(installation and installation.powerbi_version, runtime)
    builds.get(recorded)
    recipe = installation.recipe_id if installation and installation.recipe_id is not None else 'powerbi-' + recorded
    if recipe != 'powerbi-' + recorded:
        raise Error('Unsupported installation recipe; use the matching project release')


def setup_stages(wine, env, inputs, gecko):
    """Setup's resumable stages: (name, command, environment), in order."""
    init_env = dict(env, WINEDLLOVERRIDES='winemenubuilder.exe=d;mscoree,mshtml=')
    net_env = dict(env, WINEDLLOVERRIDES='winemenubuilder.exe=d;fusion=b;mscoree=n;msxml3,msxml6,msxml6r=b')
    ndp = r'HKLM\Software\Microsoft\NET Framework Setup\NDP\v4\Full'
    return [('wineboot', wine.command('wineboot.exe', '-u'), init_env),
            ('wayland', wine.reg_add_command(r'HKCU\Software\Wine\Drivers', 'Graphics', None, 'wayland'), env),
            ('win7', wine.command('winecfg.exe', '-v', 'win7'), env),
            ('dotnet40', wine.command(inputs/'dotnet40.exe', '/q', '/norestart'),
             dict(env, WINEDLLOVERRIDES='winemenubuilder.exe=d;fusion=b')),
            ('dotnet40-install-key', wine.reg_add_command(ndp, 'Install', 'REG_DWORD', '1'), env),
            ('dotnet40-version-key', wine.reg_add_command(ndp, 'Version', 'REG_SZ', '4.0.30319'), env),
            ('mscoree', wine.reg_add_command(r'HKCU\Software\Wine\DllOverrides', 'mscoree', None, 'native'), env),
            ('dotnet48', wine.command(inputs/'dotnet48.exe', '/q', '/norestart'), net_env),
            ('win10', wine.command('winecfg.exe', '-v', 'win10'), env),
            ('gecko-x86', wine.command('msiexec.exe', '/i', windows_path(gecko['x86']), '/qn'), env),
            ('gecko-x86_64', wine.command('msiexec.exe', '/i', windows_path(gecko['x86_64']), '/qn'), env),
            ('powerbi', wine.command(inputs/'powerbi.exe', '-quiet', '-norestart', 'ACCEPT_EULA=1',
                                     'DISABLE_UPDATE_NOTIFICATION=1'), env)]


def setup(paths, args):
    if not args.accept_license:
        raise Error('Read docs/reference/legal.md and Microsoft installer terms; then supply --accept-license')
    config = read_json(resource_root()/'runtime/sources.lock.json')
    selected_version = getattr(args, 'powerbi_version', config['powerbi']['version'])
    if selected_version != config['powerbi']['version']:
        config['powerbi'] = builds.get(selected_version).installer()
    # Validate user-supplied files BEFORE creating an installation or running Wine.
    check_digest(args.installer, config['powerbi']['sha256'])
    browser=config['webview2']
    payload=Path(args.webview_runtime).resolve() if args.webview_runtime else assets.download(
        browser['url'],browser['sha256'],paths.cache/'downloads')
    check_digest(payload,browser['sha256'])
    dotnet = Path(args.dotnet_installer).resolve() if args.dotnet_installer else assets.download(
        config['dotnet48']['url'], config['dotnet48']['sha256'], paths.cache/'downloads')
    check_digest(dotnet, config['dotnet48']['sha256'])
    dotnet40 = Path(args.dotnet40_installer).resolve() if args.dotnet40_installer else assets.download(
        config['dotnet40']['url'], config['dotnet40']['sha256'], paths.cache/'downloads')
    check_digest(dotnet40, config['dotnet40']['sha256'])
    gecko = {arch:assets.download(config['gecko-'+arch]['url'], config['gecko-'+arch]['sha256'],
                                paths.cache/'downloads') for arch in ('x86','x86_64')}
    with coordination.maintenance(paths):
        if paths.active.exists():
            raise Error('Already installed; use update or repair')
        runtime = install_runtime(paths, args.runtime, args.runtime_sha256)
        require_recipe(None, runtime)
        if webview_config(runtime)!=browser:
            raise Error('Runtime and CLI WebView2 recipes differ; use matching release inputs')
        # A stable pending prefix makes interrupted setup resumable at stage boundaries.
        # check_digest above proved the installer's digest is the recipe checksum.
        fingerprint = config['powerbi']['sha256'] + args.runtime_sha256 + browser['sha256']
        import hashlib
        generation = hashlib.sha256(fingerprint.encode()).hexdigest()[:16]
        prefix = paths.data/'profiles'/generation
        prefix.mkdir(parents=True, exist_ok=True, mode=0o700)
        progress = prefix/'provision.json'
        state = read_json(progress) if progress.exists() else {'stages':[]}
        log = paths.state/'setup.log'
        wine = Prefix(prefix, runtime)
        env = wine.env()
        inputs = prefix/'drive_c/powerbi-linux-inputs'
        inputs.mkdir(parents=True, exist_ok=True)
        for name, source, expected in [('dotnet40.exe', dotnet40, config['dotnet40']['sha256']),
                                       ('dotnet48.exe', dotnet, config['dotnet48']['sha256']),
                                       ('powerbi.exe', Path(args.installer).resolve(), config['powerbi']['sha256'])]:
            target = inputs/name
            if not target.exists() or digest(target) != expected:
                run(['cp','--reflink=auto',source,target],timeout=120)
        stages = setup_stages(wine, env, inputs, gecko)
        messages = {'wineboot':'Preparing your private installation...',
                    'dotnet40':'Installing Microsoft .NET prerequisites (may take several minutes without output; please wait)...',
                    'dotnet48':'Installing Microsoft .NET Framework 4.8 (may take several minutes without output; please wait)...',
                    'gecko-x86':'Preparing embedded HTML support...',
                    'powerbi':'Installing Microsoft Power BI Desktop (may take several minutes without output; please wait)...'}
        with stopping_wine(wine, env, log):
            for name, command, stage_env in stages:
                if name in state['stages']:
                    continue
                if name in messages:
                    print(messages[name], flush=True)
                # Windows ERROR_SUCCESS_REBOOT_REQUIRED (3010) arrives through
                # Wine's Unix exit status as 194. Only installers may return it.
                codes=(0,194) if name in ('dotnet40','dotnet48','powerbi') else (0,)
                run(command, env=stage_env, timeout=1800, log=log, success_codes=codes)
                wine.stop_server(env, log)
                state['stages'].append(name)
                atomic_json(progress, state)
            # Make a supplied offline CAB available to configure without copying
            # it into the prefix or downloading it again.
            downloads=paths.cache/'downloads'
            downloads.mkdir(parents=True,exist_ok=True)
            cached=downloads/browser['sha256']
            if not cached.exists():
                assets.cache_copy(payload,browser['sha256'],downloads)
            print('Preparing WebView2, fonts and compatibility fixes...', flush=True)
            hashes = configure(wine, paths, log)
            wine.stop_server(env, log)
            source = verified_webview(prefix,runtime)
            print('Finishing installation...', flush=True)
            pe_cache.prepare(source, pe_cache_dir(paths.cache, prefix))
            # Completed setup can retain verified downloads outside the prefix;
            # installer copies are unnecessary after setup has finished.
            shutil.rmtree(inputs)
            activate(paths, prefix, runtime, hashes, args.runtime_sha256, config['powerbi']['version'])
        from .desktop import integrate
        integrate(paths, args.make_default)
        paths.maintenance.unlink(missing_ok=True)
    print('Power BI installed. Open Power BI Desktop (Wine) from the application menu,\n'
          'or run pbi-linux open. For reports, use Open With in your file manager.\n'
          'Keep backups; review known issues before using important reports.\n'
          'For diagnostics, run pbi-linux doctor.')


def maintain(paths, args):
    with coordination.maintenance(paths):
        old = active(paths)
        runtime = old.runtime
        if args.command == 'repair' and not runtime_intact(runtime):
            raise Error('The installed runtime is damaged. Run pbi-linux update to restore it; a locally '
                        'built or newer runtime needs --runtime and --runtime-sha256 (or --published)')
        require_recipe(old, runtime)
        runtime_sha = old.runtime_sha256
        if args.command == 'update':
            runtime = install_runtime(paths, args.runtime, args.runtime_sha256)
            require_recipe(old, runtime)
            runtime_sha = args.runtime_sha256
        prefix = old.prefix
        settings(paths)  # A broken settings file fails here, before anything changes.
        print('WARNING: ' + args.command + ' modifies this installation in place; '
              'no snapshot or automatic rollback is available. Back up important files yourself. '
              'An interrupted or failed operation may require repair or reinstallation.', flush=True)
        wine = Prefix(prefix, runtime)
        log, env = paths.state/'maintenance.log', wine.env()
        state = {'schema':1, 'command':args.command, 'prefix':str(prefix),
                 'runtime':str(runtime), 'status':'running'}
        atomic_json(paths.maintenance, state)
        paths.previous.unlink(missing_ok=True)
        try:
            with stopping_wine(wine, env, log):
                init_env = dict(env, WINEDLLOVERRIDES='winemenubuilder.exe=d;mscoree,mshtml=')
                run(wine.command('wineboot.exe', '-u'), env=init_env, log=log)
                hashes = configure(wine, paths, log)
                wine.stop_server(env, log)
                pe_cache.prepare(verified_webview(prefix,runtime), old.pe_cache)
            version = old.desktop_version()
            activate(paths, prefix, runtime, hashes, runtime_sha, version)
        except (Exception, KeyboardInterrupt) as exc:
            atomic_json(paths.maintenance, {**state, 'status':'failed'})
            if isinstance(exc, KeyboardInterrupt):
                raise
            raise Error('In-place maintenance failed; the installation may be partially modified. '
                        'Run repair or repeat update; no automatic rollback is available. ' + str(exc)) from exc
        paths.maintenance.unlink()
        # Menu entries and file associations do not change the installation, so a
        # failure here must not mark maintenance failed and block every launch.
        from .desktop import integrate
        try:
            integrate(paths)
        except (Error, OSError, subprocess.SubprocessError) as exc:
            print('WARNING: the menu entry and file associations could not be refreshed (' + str(exc) +
                  '); Power BI still opens with pbi-linux open. Run pbi-linux repair to retry.', file=sys.stderr)
    print('Installation maintained in place; no snapshot was created or retained.')


def rollback(paths):
    raise Error('Rollback is no longer available: maintenance runs in place without snapshots. '
                'Run repair or restore your own external backup. Existing profile directories are not deleted.')
