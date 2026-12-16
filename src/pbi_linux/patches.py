# SPDX-License-Identifier: GPL-3.0-or-later
import os
import hashlib
import re
from pathlib import Path
import shutil
import xml.etree.ElementTree as ElementTree
from .common import Error, check_digest, digest, run, wine_env
from . import autorecovery, dialog_serializers, legacy_html, options_show, signin, text_pickers, tooltips

ORIGINALS = {
    'Microsoft.PowerBI.Client.Shared.dll': '1dc130d913b92f315b81aa5162e8fa74e8a0279742f988561680111d5189ff78',
    'Microsoft.PowerBI.Client.Windows.dll': '5284e48755ca5d0911f8af46650d1aa12a36389f008e6005ac5f188071808cd4',
    'msmdsrv.exe': '7975dcb62edd6e53cc16fe808f66dbf0551cb155069138d68080c4bd32e92a1d',
    'Microsoft.Mashup.Client.UI.dll': legacy_html.UI_ORIGINAL_SHA256,
}
# 2.159.883.0. The name dates from when that build was the current one.
CURRENT_ORIGINALS = {
    'Microsoft.PowerBI.Client.Shared.dll': 'b374f445156cea1caf13eabbfc0b03ee8d2179a75039713f0dfc9cad2535c10a',
    'Microsoft.PowerBI.Client.Windows.dll': '5c49618814888815ec3649ad2bf7dcf0209de1b3722d30372c126b3ebaf79938',
    'msmdsrv.exe': '90dd9882dd0ef22c1a49261099021798d1edf4817afff6b336322e7651659495',
    'Microsoft.Mashup.Client.UI.dll': legacy_html.UI_2159_ORIGINAL_SHA256,
}
# 2.159.1231.0 rebuilt the three managed assemblies; msmdsrv.exe is unchanged.
ORIGINALS_2159_1231 = {
    'Microsoft.PowerBI.Client.Shared.dll': '3c4a994c17a3a61396711c6986b2a03f898bca9eb6973b893a91207fc68a99bc',
    'Microsoft.PowerBI.Client.Windows.dll': '708f3de4cffe09a0c3aed30db5f0af820c3a7219b7924f0fac062b815d8e6c32',
    'msmdsrv.exe': CURRENT_ORIGINALS['msmdsrv.exe'],
    'Microsoft.Mashup.Client.UI.dll': legacy_html.UI_2159_1231_ORIGINAL_SHA256,
}
ORIGINALS_2160 = {
    'Microsoft.PowerBI.Client.Shared.dll': '4a3637c56291d3b1057ad6c792fd7ef8a0f6e11e9664b1bcf864f38722b027c2',
    'Microsoft.PowerBI.Client.Windows.dll': 'd6608ce05d09d0601fd36c99d6a91c606025b369839930b5f55c0a9deffc2f50',
    'msmdsrv.exe': '81b10be9ef3245c9f39647b75c92315007bf59726dbab74f7d49f309392a97bf',
    'Microsoft.Mashup.Client.UI.dll': legacy_html.UI_2160_ORIGINAL_SHA256,
}
ORIGINALS_2160_1233 = {
    'Microsoft.PowerBI.Client.Shared.dll': 'c4400a29241e9b25003f3a1ae8dc6e21e2be32d2c9cb89dddb4276e96b8f6a9d',
    'Microsoft.PowerBI.Client.Windows.dll': '20356063c4f951b9b48fadfeb0f7d385e2ec18bc068fe03e8a4a0117ac685524',
    'msmdsrv.exe': ORIGINALS_2160['msmdsrv.exe'],
    'Microsoft.Mashup.Client.UI.dll': legacy_html.UI_2160_1233_ORIGINAL_SHA256,
}
# 2.161.732.0 (December 2026) rebuilt all four files.
ORIGINALS_2161 = {
    'Microsoft.PowerBI.Client.Shared.dll': '089e8279556d9624f2b6671e9e977f37332b884f79baaeafb023132f222ffcd5',
    'Microsoft.PowerBI.Client.Windows.dll': 'd7e70eea9888bfb59543d205c3ef185359e152119a83fc8a54568d0803953d27',
    'msmdsrv.exe': '9b5a2cd85948a6d98e9264e446bd078fe591e2f298961bfa314f64125ef79f2c',
    'Microsoft.Mashup.Client.UI.dll': legacy_html.UI_2161_ORIGINAL_SHA256,
}
# The exact PBIDesktop.exe.config each build installs. 2.158.1177.0 and
# 2.159.883.0 can no longer be downloaded to check theirs, so their
# configuration stays as installed and launch names the manager instead.
CONFIG_ORIGINALS = {
    '2.161.732.0': '4bc806988b7aa2780e1e4e20043ee7d089f950105888e1585265882b5b257158',
    '2.160.1233.0': 'd9933f4a2e187e24f6bdad1a99aba54220723c759c0bb458fdf7940577251d3a',
    '2.159.1231.0': '1e6ddfd4196e6b8b6accef7fb2d0c21a7bf53daf1199d17059c3856291c60109',
    '2.160.1151.0': 'd9933f4a2e187e24f6bdad1a99aba54220723c759c0bb458fdf7940577251d3a',
}
RECIPES = {'2.158.1177.0': ORIGINALS, '2.159.883.0': CURRENT_ORIGINALS,
           '2.159.1231.0': ORIGINALS_2159_1231, '2.160.1151.0': ORIGINALS_2160,
           '2.160.1233.0': ORIGINALS_2160_1233, '2.161.732.0': ORIGINALS_2161}
# Builds whose assemblies were available to verify the shared dialog
# serializers, the Options show call and the Auto recovery dialog against.
DIALOG_RECIPES = ('2.159.1231.0', '2.160.1151.0', '2.160.1233.0', '2.161.732.0')


def ui_patched_hash(version):
    """The complete Microsoft.Mashup.Client.UI.dll that setup and repair write."""
    if version in DIALOG_RECIPES:
        return options_show.UI_PATCHED_SHA256[version]
    return legacy_html.patched_hash(version)


def config_original(originals):
    """The verified original PBIDesktop.exe.config checksum for a recipe, or None."""
    if originals is ORIGINALS_2161:
        return CONFIG_ORIGINALS['2.161.732.0']
    if originals is ORIGINALS_2160_1233:
        return CONFIG_ORIGINALS['2.160.1233.0']
    if originals is ORIGINALS_2160:
        return CONFIG_ORIGINALS['2.160.1151.0']
    if originals is ORIGINALS_2159_1231:
        return CONFIG_ORIGINALS['2.159.1231.0']
    return None


def originals_for(desktop_sha256):
    """Select one complete recipe from the exact Desktop assembly; 2.158 otherwise."""
    for recipe in (ORIGINALS_2161, ORIGINALS_2160_1233, ORIGINALS_2160, ORIGINALS_2159_1231, CURRENT_ORIGINALS):
        if recipe['Microsoft.PowerBI.Client.Windows.dll'] == desktop_sha256:
            return recipe
    return ORIGINALS

NATIVE_DIALOG = 'PowerBISaveDialog.dll'
CACHE_COMPAT = 'PowerBICacheCompatibility.dll'
WINDOW_FRAME = 'PowerBIWindowFrame.dll'
DESKTOP_CONFIG = 'PBIDesktop.exe.config'
MANAGER_ASSEMBLY = 'PowerBICompositionManager'
MANAGER_TYPE = 'CompositionManager'


def patch_config(source):
    """Name the production AppDomain manager in Desktop's own configuration.

    The CLR removes APPDOMAIN_MANAGER_ASM and APPDOMAIN_MANAGER_TYPE from the
    process environment once it has read them. A Desktop started by Desktop
    (opening a report beside an open one, a recent file, a restart) therefore
    ran without the manager, lost its culture workaround and crashed in
    AppModule.Run. Every PBIDesktop.exe start reads this file; no other
    program does, so Desktop's other .NET children stay as they were.
    """
    _require_xml(source, 'Incomplete or damaged Desktop configuration; reinstall Power BI Desktop')
    if b'appDomainManager' in source:
        raise Error('Unexpected AppDomain manager in the Desktop configuration')
    match = re.search(rb'<runtime>(\r?\n)', source)
    if source.count(b'<runtime') != 1 or not match:
        raise Error('Unexpected runtime section in the Desktop configuration')
    newline = match.group(1)
    elements = (b'    <appDomainManagerAssembly value="' + MANAGER_ASSEMBLY.encode() + b'" />' + newline +
                b'    <appDomainManagerType value="' + MANAGER_TYPE.encode() + b'" />' + newline)
    patched = source[:match.end()] + elements + source[match.end():]
    _require_xml(patched, 'Unexpected Desktop configuration patch output')
    return patched


def _require_xml(data, message):
    # The configuration has no recipe hash, unlike the assemblies. A short copy
    # (an interrupted backup) still has its <runtime> line but no longer parses.
    try:
        ElementTree.fromstring(data)
    except ElementTree.ParseError as exc:
        raise Error(message) from exc


def _backup(source, backup):
    """Copy an original under a temporary name first, then rename it.

    Every later repair reads the backup instead of bin. A copy cut short (a full
    disk, Ctrl-C, a closed terminal) under the final name would be taken for the
    original and break each repair after it.
    """
    backup.parent.mkdir(parents=True, exist_ok=True)
    partial = backup.with_name(backup.name + '.partial')
    shutil.copy2(source, partial)
    os.replace(partial, backup)


def build_native_dialog(helpers, wine, env, log, key):
    # Own sources ship in the RPM; the pinned Wine runtime need not be rebuilt.
    sources = Path(__file__).resolve().parents[1] / 'helpers'
    for name in ('PowerBISaveDialog.cs', 'PatchSavePrompt.cs', 'PatchStoreRating.cs'):
        shutil.copy2(sources / name, helpers / name)
    compiler = r'C:\windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe'
    run([wine, compiler, '/nologo', '/optimize+', '/target:library',
         r'/out:unsigned\PowerBISaveDialog.dll', '/r:System.Windows.Forms.dll',
         '/r:System.Drawing.dll', 'PowerBISaveDialog.cs'], env=env, cwd=helpers, log=log)
    run([wine, compiler, '/nologo', '/optimize+', '/r:dnlib.dll', '/r:System.Core.dll',
         '/out:PatchSavePrompt.exe', 'PatchSavePrompt.cs'], env=env, cwd=helpers, log=log)
    run([wine, compiler, '/nologo', '/optimize+', '/r:dnlib.dll', '/r:System.Core.dll',
         '/out:PatchStoreRating.exe', 'PatchStoreRating.cs'], env=env, cwd=helpers, log=log)
    run([wine, helpers / 'PatchSavePrompt.exe', '--sign-dialog',
         r'C:\powerbi-linux-setup\unsigned\PowerBISaveDialog.dll',
         r'C:\powerbi-linux-setup\PowerBISaveDialog.dll',
         'Z:' + str(key).replace('/', '\\')], env=env, log=log)


def build_cache_compatibility(helpers, bin_dir, wine, env, log, key):
    sources = Path(__file__).resolve().parents[1] / 'helpers'
    for name in ('PowerBICacheCompatibility.cs', 'PatchCacheCompatibility.cs'):
        shutil.copy2(sources / name, helpers / name)
    compiler = r'C:\windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe'
    win = lambda path: 'Z:' + str(path).replace('/', '\\')
    # Newtonsoft.Json is the pinned Desktop's existing local dependency; it is
    # not bundled in the RPM or replaced by this helper.
    run([wine, compiler, '/nologo', '/optimize+', '/target:library',
         '/r:' + win(bin_dir / 'Newtonsoft.Json.dll'),
         r'/out:unsigned\PowerBICacheCompatibility.dll', 'PowerBICacheCompatibility.cs'],
        env=env, cwd=helpers, log=log)
    run([wine, compiler, '/nologo', '/optimize+', '/r:dnlib.dll', '/r:System.Core.dll',
         '/out:PatchCacheCompatibility.exe', 'PatchCacheCompatibility.cs'],
        env=env, cwd=helpers, log=log)
    run([wine, helpers / 'PatchCacheCompatibility.exe', '--sign-helper',
         win(helpers / 'unsigned' / CACHE_COMPAT), win(helpers / CACHE_COMPAT), win(key)],
        env=env, log=log)


def build_window_frame(helpers, wine, env, log, key):
    sources = Path(__file__).resolve().parents[1] / 'helpers'
    for name in ('PowerBIWindowFrame.cs', 'PatchWindowFrame.cs'):
        shutil.copy2(sources / name, helpers / name)
    compiler = r'C:\windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe'
    win = lambda path: 'Z:' + str(path).replace('/', chr(92))
    run([wine, compiler, '/nologo', '/optimize+', '/target:library',
         '/r:System.Windows.Forms.dll', '/r:System.Drawing.dll',
         r'/out:unsigned\PowerBIWindowFrame.dll', 'PowerBIWindowFrame.cs'],
        env=env, cwd=helpers, log=log)
    run([wine, compiler, '/nologo', '/optimize+', '/r:dnlib.dll',
         '/out:PatchWindowFrame.exe', 'PatchWindowFrame.cs'], env=env, cwd=helpers, log=log)
    run([wine, helpers / 'PatchWindowFrame.exe', '--sign-helper',
         win(helpers / 'unsigned' / WINDOW_FRAME), win(helpers / WINDOW_FRAME), win(key)],
        env=env, log=log)


def self_token(source):
    data = bytearray(source)
    builds = {
        CURRENT_ORIGINALS['msmdsrv.exe']: (
            1161876, 'ff156e5f2b02488bc8ff154d6b2b02', 48001650,
            '1ef50a9a52da6693ebeaa439da01ca7b2142247b340e90c4eaea579243621d35'),
        ORIGINALS_2160['msmdsrv.exe']: (
            1694964, 'ff154e1d2002488bc8ff15fd292002', 47786518,
            'afb47caa540181e90d44ec0570b5e8b19a83fa2f17e5d6bd768d00227269d1e5'),
        ORIGINALS_2161['msmdsrv.exe']: (
            1949572, 'ff15b6fa1c02488bc8ff1555081d02', 47821468,
            'ac2d1fdc03c4e433e23942bb8de3f6ca263a77555f746a83b148a6af520a9404'),
    }
    sha = hashlib.sha256(source).hexdigest()
    if sha in builds:
        offset, expected, name_offset, patched = builds[sha]
        expected = bytes.fromhex(expected)
        if data[offset:offset + len(expected)] != expected:
            raise Error('Unexpected versioned impersonation call site')
        name = b'ImpersonateAnonymousToken\0'
        if data[name_offset:name_offset + len(name)] != name:
            raise Error('Unexpected versioned impersonation import')
        data[offset:offset + 9] = bytes.fromhex('b9 02 00 00 00 90 90 90 90')
        data[name_offset:name_offset + len(name)] = b'ImpersonateSelf\0'.ljust(len(name), b'\0')
        result = bytes(data)
        if hashlib.sha256(result).hexdigest() != patched:
            raise Error('Unexpected versioned impersonation patch output')
        return result
    if data[0x16f0c4:0x16f0cd] != bytes.fromhex('ff 15 3e 69 2f 02 48 8b c8'):
        raise Error('Unexpected impersonation call site')
    if data[0x16f0cd:0x16f0d3] != bytes.fromhex('ff 15 0d 75 2f 02'):
        raise Error('Unexpected impersonation call')
    offset, name = 0x2e803fa, b'ImpersonateAnonymousToken\0'
    if data[offset:offset+len(name)] != name:
        raise Error('Unexpected impersonation import')
    data[0x16f0c4:0x16f0cd] = bytes.fromhex('b9 02 00 00 00 90 90 90 90')
    data[offset:offset+len(name)] = b'ImpersonateSelf\0'.ljust(len(name), b'\0')
    return bytes(data)


def install(prefix, runtime, log):
    bin_dir = prefix / 'drive_c/Program Files/Microsoft Power BI Desktop/bin'
    wine, env = runtime / 'bin/wine', wine_env(prefix)
    env['WINEDLLOVERRIDES'] = 'winemenubuilder.exe=d;msxml3,msxml6,msxml6r=b'
    backups = prefix / 'powerbi-linux-originals'
    backups.mkdir(exist_ok=True)
    desktop_source = backups / 'Microsoft.PowerBI.Client.Windows.dll'
    if not desktop_source.exists():
        desktop_source = bin_dir / desktop_source.name
    originals = originals_for(digest(desktop_source))
    # Validate every input before replacing any file.
    for name, expected in originals.items():
        backup = backups / name
        check_digest(backup if backup.exists() else bin_dir / name, expected)
    # Resolve the guarded resource recipe before replacing any application file.
    # A stale recipe must fail alongside input validation, not after other patches.
    ui_name = 'Microsoft.Mashup.Client.UI.dll'
    ui_source = backups / ui_name
    if not ui_source.exists():
        ui_source = bin_dir / ui_name
    patched_ui = legacy_html.patch_ui(ui_source.read_bytes())
    dialogs = any(originals is recipe for recipe in (ORIGINALS_2159_1231, ORIGINALS_2160, ORIGINALS_2160_1233,
                                                    ORIGINALS_2161))
    if dialogs:
        patched_ui = options_show.patch_ui(dialog_serializers.patch_ui(patched_ui))
    windows_name = 'Microsoft.PowerBI.Client.Windows.dll'
    windows_source = backups / windows_name
    if not windows_source.exists():
        windows_source = bin_dir / windows_name
    # The 2.158 fallback keeps signin's own fixed whole-file guard.
    patched_windows = (signin.patch_windows(windows_source.read_bytes())
                       if originals is ORIGINALS else
                       signin.patch_windows(windows_source.read_bytes(), originals[windows_name]))
    if dialogs:
        # The other builds' assemblies were not available to check the
        # resource against, so they stay as they were.
        patched_windows = autorecovery.patch_windows(patched_windows)
    picker_name = text_pickers.DOCUMENT
    picker_source = backups / picker_name
    if not picker_source.exists():
        picker_source = bin_dir / picker_name
    patched_picker = tooltips.patch_document(text_pickers.patch_document(picker_source.read_bytes()))
    config_source = backups / DESKTOP_CONFIG
    if not config_source.exists():
        config_source = bin_dir / DESKTOP_CONFIG
    config_hash = config_original(originals)
    if config_hash:
        check_digest(config_source, config_hash)
        patched_config = patch_config(config_source.read_bytes())
    else:
        # Unverified build: the original configuration, as an earlier repair may
        # have changed it before the checksum was required.
        patched_config = config_source.read_bytes() if config_source.parent == backups else None
    for name in (*originals, picker_name, *((DESKTOP_CONFIG,) if config_hash else ())):
        backup = backups / name
        if not backup.exists():
            _backup(bin_dir / name, backup)
    helpers = prefix / 'drive_c/powerbi-linux-setup'
    helpers.mkdir(exist_ok=True)
    for source in (runtime / 'helpers').iterdir():
        if source.is_file():
            shutil.copy2(source, helpers / source.name)
    # New exact Desktop recipes may need additional WinRT type shapes without
    # changing Wine. Compile the CLI's reviewed shim rather than an older copy
    # bundled in the selected runtime archive.
    shutil.copy2(Path(__file__).resolve().parents[1] / 'helpers/WinRTStubs.cs', helpers / 'WinRTStubs.cs')
    key = helpers / 'stubs.snk'
    windows_input = helpers / 'Desktop-email-dialog-input.dll'
    if not key.exists():
        run([wine, helpers / 'MakeKey.exe', r'C:\powerbi-linux-setup\stubs.snk'], env=env, log=log)
    try:
        csc = r'C:\windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe'
        (helpers/'unsigned').mkdir(exist_ok=True)
        run([wine, csc, '/nologo', '/target:library', r'/out:unsigned\WinRTStubs.dll',
             'WinRTStubs.cs'], env=env, cwd=helpers, log=log)
        # Native csc strong-name signing fails on Wine (CS1548/8013141e). dnlib
        # signs the same assembly with the locally generated key.
        run([wine,helpers/'SignStubs.exe',r'C:\powerbi-linux-setup\unsigned\WinRTStubs.dll',
             r'C:\powerbi-linux-setup\WinRTStubs.dll',r'C:\powerbi-linux-setup\stubs.snk'],env=env,log=log)
        build_native_dialog(helpers, wine, env, log, key)
        build_cache_compatibility(helpers, bin_dir, wine, env, log, key)
        build_window_frame(helpers, wine, env, log, key)
        windows_input.write_bytes(patched_windows)
        for patcher, name in [('PatchShared.exe', 'Microsoft.PowerBI.Client.Shared.dll'),
                              ('PatchWinRT.exe', 'Microsoft.PowerBI.Client.Windows.dll')]:
            out = helpers / name
            source = windows_input if patcher == 'PatchWinRT.exe' else backups / name
            args = [wine, helpers / patcher, 'Z:' + str(source).replace('/', '\\'),
                    'Z:' + str(out).replace('/', '\\')]
            if patcher == 'PatchWinRT.exe':
                args.append('Z:' + str(key).replace('/', '\\'))
            run(args, env=env, log=log)
            if patcher == 'PatchWinRT.exe':
                store_out = helpers / (name + '.store')
                run([wine, helpers / 'PatchStoreRating.exe',
                     *['Z:' + str(file).replace('/', '\\') for file in (out, store_out)]],
                    env=env, log=log)
                os.replace(store_out, out)
                cache_out = helpers / (name + '.cache')
                run([wine, helpers / 'PatchCacheCompatibility.exe',
                     *['Z:' + str(file).replace('/', '\\') for file in (out, cache_out, helpers / CACHE_COMPAT)]],
                    env=env, log=log)
                os.replace(cache_out, out)
                frame_out = helpers / (name + '.frame')
                run([wine, helpers / 'PatchWindowFrame.exe',
                     *['Z:' + str(file).replace('/', chr(92)) for file in (out, frame_out, helpers / WINDOW_FRAME)]],
                    env=env, log=log)
                os.replace(frame_out, out)
                native_out = helpers / (name + '.native')
                run([wine, helpers / 'PatchSavePrompt.exe',
                     *['Z:' + str(file).replace('/', '\\') for file in (
                         out, native_out, bin_dir / 'Microsoft.Mashup.Client.UI.dll', helpers / NATIVE_DIALOG)]],
                    env=env, log=log)
                os.replace(native_out, out)
            os.replace(out, bin_dir / name)
        patched = self_token((backups / 'msmdsrv.exe').read_bytes())
        out = bin_dir / 'msmdsrv.exe.new'
        out.write_bytes(patched)
        os.replace(out, bin_dir / 'msmdsrv.exe')
        name = 'Microsoft.Mashup.Client.UI.dll'
        out = bin_dir / (name + '.new')
        out.write_bytes(patched_ui)
        os.replace(out, bin_dir / name)
        for name in ('WinRTStubs.dll', 'PowerBIDiagnostics.dll', 'PowerBICompositionManager.dll', NATIVE_DIALOG, CACHE_COMPAT, WINDOW_FRAME):
            shutil.copy2(helpers / name, bin_dir / name)
        run([wine, helpers/'EnableModernEditor.exe'], env=env, log=log)
        signin.configure_browser(prefix, wine, env, helpers, log)
        out = bin_dir / (picker_name + '.new')
        out.write_bytes(patched_picker)
        os.replace(out, bin_dir / picker_name)
        if patched_config is not None:
            out = bin_dir / (DESKTOP_CONFIG + '.new')
            out.write_bytes(patched_config)
            os.replace(out, bin_dir / DESKTOP_CONFIG)
    finally:
        key.unlink(missing_ok=True)
        windows_input.unlink(missing_ok=True)
    # Only a configuration that names the manager is recorded: launch names it otherwise.
    return {name: digest(bin_dir/name) for name in (*originals, 'WinRTStubs.dll',
                                                   'PowerBIDiagnostics.dll', 'PowerBICompositionManager.dll', NATIVE_DIALOG, CACHE_COMPAT, WINDOW_FRAME, picker_name,
                                                   *((DESKTOP_CONFIG,) if config_hash else ()))}
