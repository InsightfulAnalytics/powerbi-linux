# SPDX-License-Identifier: GPL-3.0-or-later
"""Restore Wine's legacy HTML registration after the application installers."""
from pathlib import Path
import hashlib
import re
from .common import Error, run, wine_env
from . import options_layout


REGISTRATIONS = {
    r'PROTOCOLS\Handler\about': '{3050F406-98B5-11CF-BB82-00AA00BDCE0B}',
    r'PROTOCOLS\Handler\res': '{3050F3BC-98B5-11CF-BB82-00AA00BDCE0B}',
    r'MIME\Database\Content Type\text/html': '{25336920-03F9-11CF-8FD0-00AA00686F13}',
}

UI_ORIGINAL_SHA256 = '28829058269cd42b5f731db43f94bcf34baf50d1cdf1ad624c0696468e3fadb7'
_UI_BASE_SHA256 = 'a700f3e4b37e586d5529518176573ad62c88c79fe76525a46d0a437b23d0a855'
UI_2159_ORIGINAL_SHA256 = '15a88f90544f1a2c7f002f0de05c6aed65dcfcda1074a0ab847f3623e55ecb3d'
_UI_2159_BASE_SHA256 = 'a2c3db990ed08e371356aec9055d9d46026978413472512873385593917e6c94'
UI_2159_1231_ORIGINAL_SHA256 = '1b90774991b5a1951ec8ac712bf079388d4feef1ed49edeebaf908702400bbb9'
_UI_2159_1231_BASE_SHA256 = '072a113c12b0cfb170e8ab00eb3e05a58237d2581ac9c479e9e4c858667d7749'
UI_2160_ORIGINAL_SHA256 = '8a33233c5c17414210a0a1da096014923c0d46aa48d4ae93a4830689ddb794fd'
_UI_2160_BASE_SHA256 = '9196e9d2c56a0ab88ff898d52604558cdc7b468a5407b18652c76dc158932cd6'
UI_PATCHED_SHA256 = options_layout.PATCHED['2.158.1177.0']
UI_2159_PATCHED_SHA256 = options_layout.PATCHED['2.159.883.0']
# 2.159.1231.0 and 2.160.1151.0 have one more step after the Options recipe:
# see _patch_sources_scroll.
_UI_2159_1231_OPTIONS_SHA256 = options_layout.PATCHED['2.159.1231.0']
UI_2159_1231_PATCHED_SHA256 = '426f5e8896f52b358139f7368d7be475bf5bcf0130e87631f029e1b906ef47d2'
UI_2161_ORIGINAL_SHA256 = 'c16cd4e493457d12c86ee2cfd15da2e13666b7b62357fdba60f26724d87afa01'
_UI_2161_BASE_SHA256 = '34272223c404a56b505222dd676dd0e912dfd5b3c63a4d0426f8929271865bbd'
UI_2161_PATCHED_SHA256 = '8bfd269152f950f6d26de9e13aeefa3e7fead98329ffe2870426de766edfd768'
UI_2160_1233_ORIGINAL_SHA256 = '312ce2e96636eaa995f33038daaa2398e64cf714d4e5910419f460727d73a806'
_UI_2160_1233_BASE_SHA256 = 'a2f95a0cfdc812daf3585f6a0aeb267eee370ef44266c5ae877d1998516afa69'
UI_2160_1233_PATCHED_SHA256 = 'c8a9f33589964bb88df98b7ac934392e06d6dd44c4313173e532d726d12cddf5'
_UI_2160_OPTIONS_SHA256 = options_layout.PATCHED['2.160.1151.0']
UI_2160_PATCHED_SHA256 = 'c7d7c812a97e36b31ed7c262b0c49eae8443a3d19c07002d06af1df46b8811ff'
# Exact originals: unchanged resources shifted from the 2.158 layout.
_SHIFTED_UI_BUILDS = {
    UI_2159_ORIGINAL_SHA256: (256, _UI_2159_BASE_SHA256),
    UI_2159_1231_ORIGINAL_SHA256: (328, _UI_2159_1231_BASE_SHA256),
    UI_2161_ORIGINAL_SHA256: (-1193, _UI_2161_BASE_SHA256),
    UI_2160_1233_ORIGINAL_SHA256: (-704, _UI_2160_1233_BASE_SHA256),
    UI_2160_ORIGINAL_SHA256: (-704, _UI_2160_BASE_SHA256),
}


def patched_hash(version):
    if version == '2.161.732.0':
        return UI_2161_PATCHED_SHA256
    if version == '2.160.1233.0':
        return UI_2160_1233_PATCHED_SHA256
    if version == '2.160.1151.0':
        return UI_2160_PATCHED_SHA256
    if version == '2.159.1231.0':
        return UI_2159_1231_PATCHED_SHA256
    if version == '2.159.883.0':
        return UI_2159_PATCHED_SHA256
    if version == '2.158.1177.0':
        return UI_PATCHED_SHA256
    raise Error('Unsupported Power BI HTML recipe version')
_PERMISSIONS_ASSEMBLY_SHA256 = '8aee5abdd62ef384f49e08cb9931093dab7a1b8df1ddb885af9d0b1ea4358c62'
_LIST_PATCHED_SHA256 = 'd7090533813cfce872e79b5bfe7d968af5461c6ee8b7a3ba6110e9358abd586e'
_CREDENTIALS_PATCHED_SHA256 = '16dcd45c8a7111ce39e3967cbc36d80116d87c0b4e2945b3af39840c9504841c'
_TEXT_OVERFLOW_SHA256 = '7cedcac43961e8f0abaa986b7130050ca3bceb43721c07228952e4047e899d40'
_RESOURCE_OFFSET, _RESOURCE_SIZE = 9028422, 4401
_ANCHOR = (
    b'    // In IE8, :focusable selects hidden INPUT elements as well, which fails when we try to call\r\n'
    b'    // focus() on them. So here we replace the selector with one that filters out those elements.\r\n'
)
_REMOVED_COMMENT = b'    // JQuery strips \\r from \\r\\n. \r\n    // See: http://api.jquery.com/val/\r\n'
_HOOK = (
    b'    // Wine: bypass the textOverflow property setter.\r\n'
    b'    try{document.createElement("div").style.textOverflow="ellipsis";}\r\n'
    b'    catch(e){if(e.number===-2147467263)$.cssHooks.textOverflow={set:function(n,v){'
    b'n.style.setProperty("text-overflow",v,"");}};else throw e;}\r\n'
)
_DIALOG_OFFSET, _DIALOG_SIZE = 8877875, 2403
_SHOW = b'        ClientShared.ModalDialog.showDialog(options);\r\n'
_DIALOG_HOOK = (
    b'setTimeout(function(){if($(".modal-main.o-group-challengeDialog").length){'
    b'$(".modal-leftBar.js-maxHeight").css("height","");'
    b'ClientShared.ModalDialog.resizeMaxHeights();'
    b'ClientShared.ModalDialog._resizeHost($("#modalDialog"));}},0);\r\n'
)
_DIALOG_COMMENTS = (
    b'        /// <param name="dialogResult" type="Number" />\r\n',
    b'        /// <param name="returnValue" type="Object" />\r\n',
    b'        /// <returns type="$.Deferred" />\r\n',
    b'// remove a test only dependence on editor.js\r\n',
    b'// The editor is not busy and has finished all queued blocking and non-blocking tasks\r\n',
    b'// The editor is busy executing a task that requires the editor to be blocked\r\n',
)
_SOURCES_OFFSET, _SOURCES_SIZE = 8948239, 22577
_SOURCES_ORIGINAL = '4cdedd35d3d6331abe432fb04fdc9d5b074a3004ac62b5f79592ba38d60ff1ae'
_SOURCES_PATCHED = 'e0a70ae8d5e1a46dfd709e1deda27bd1887c85a292dee2e6fab4e7f18fc2722d'
_SOURCES_SHOW = b'        KoFloatingDialog.show({\r\n            enableWindowAutoSize: true\r\n        });\r\n'
_SOURCES_HOOK = b'        setTimeout(function(){var l=_viewModel._virtualizedList;if(l&&l._numberOfItemsInPage===0)l._onResize();},0);\r\n'
_SOURCES_COMMENTS = (
    b'        // This method allows to exclude _tabbingManager and _selectionEventHandler from the serialization\r\n',
    b'            // Reset the selected count, since view model changes can modify the count without going through knockout \r\n',
)
# Data source settings: Wine's HTML engine lays the dialog body out five pixels
# shorter than its content. The body then shows a vertical scroll bar, which
# narrows it below its fixed-width children and adds a horizontal one; the
# sort button is clipped. The source list scrolls by itself and the body is
# sized to its content, so it never needs to scroll.
_SOURCES_SCROLL_HOOK = b'        $("#dialogContent").css("overflow","hidden");\r\n'
_SOURCES_SCROLL_PATCHED = '327b33925c04049b290850bc01d819f1665eff19860d35410187b2b3619caa01'
_PERMISSIONS_OFFSET, _PERMISSIONS_SIZE = 8973278, 4052
_PERMISSIONS_ORIGINAL = 'f282a621fec318a19a9a5f3637b79ce5f7d85d1125f58c4eb94bcd3f5b441b8f'
_PERMISSIONS_PATCHED = '31ddd388983611243e143956c1dd3ff08ddf78a0c408062e33f8e7d720b8360e'
_PERMISSIONS_ANCHOR = b'        ViewModel.prototype.updateViewModel = function (jsonViewModel) {\r\n'
# The original JsonViewModel contract. Native host and button objects are not
# wire data: traversing them in ko.toJSON calls COM members with wrong arity.
_PERMISSIONS_FIELDS = (
    'credentialType supportsEncryption isEncrypted firewallSetting firewallSettingNames '
    'nativeQueriesCount resourceName displayName iconClass supportsNativeQuery '
    'hasCredential supportsCredential canEditPrivacyLevel'
)
_PERMISSIONS_HOOK = (
    '        ViewModel.prototype.getJSON=function(){var o={},v=this;$.each("' +
    _PERMISSIONS_FIELDS + '".split(" "),function(_,k){o[k]=ko.utils.unwrapObservable(v[k]);});'
    'return JSON.stringify(o);};\r\n'
).encode('ascii')
_OPTIONS_OFFSET, _OPTIONS_SIZE = 8977334, 2296
_OPTIONS_ORIGINAL = '01d48fae31004dc42d752308d2fff0c04ed29d0eff6e8907c61787caecc03f1b'
_OPTIONS_PATCHED = '98c2ceab28611a983e55846929e28b30f66dfb369ac2ae454a5b1c1ec58df459'
_OPTIONS_ANCHOR = b'        _groupTabControl.load($(".o-group-options"));\r\n'
_OPTIONS_HOOK = (
    b'        _groupTabControl.load($(".o-group-options")).then(function(){'
    b'var fit=function(){var p=_groupTabControl.panes.element[0],b=document.querySelector(".o-group-body");'
    b'p.style.maxHeight=Math.max(0,b.getBoundingClientRect().bottom-p.getBoundingClientRect().top)+"px";};'
    b'$(window).on("resize",function(){setTimeout(fit,0);});setTimeout(fit,0);});\r\n'
)


def _patch_options_base(source):
    """Keep the existing Options scroll pane inside the visible dialog body."""
    sha = hashlib.sha256(source).hexdigest()
    if sha == _UI_BASE_SHA256:
        return source
    if sha != _PERMISSIONS_ASSEMBLY_SHA256:
        raise Error('Unsupported HTML assembly for Options layout patch')
    resource = source[_OPTIONS_OFFSET:_OPTIONS_OFFSET + _OPTIONS_SIZE]
    if (hashlib.sha256(resource).hexdigest() != _OPTIONS_ORIGINAL or
            resource.count(_OPTIONS_ANCHOR) != 1):
        raise Error('Unexpected Options layout resource')
    updated = re.sub(rb'(?m)^ +', b'', resource.replace(_OPTIONS_ANCHOR, _OPTIONS_HOOK))
    if len(updated) > _OPTIONS_SIZE:
        raise Error('Options layout hook exceeds its resource')
    updated = updated.ljust(_OPTIONS_SIZE, b' ')
    if hashlib.sha256(updated).hexdigest() != _OPTIONS_PATCHED:
        raise Error('Unexpected Options layout resource output')
    output = source[:_OPTIONS_OFFSET] + updated + source[_OPTIONS_OFFSET + _OPTIONS_SIZE:]
    if hashlib.sha256(output).hexdigest() != _UI_BASE_SHA256:
        raise Error('Unexpected Options layout assembly output')
    return output


def _patch_permissions_base(source):
    """Upgrade the verified source-list recipe without altering permission handlers."""
    sha = hashlib.sha256(source).hexdigest()
    if sha == _UI_BASE_SHA256:
        return source
    if sha == _PERMISSIONS_ASSEMBLY_SHA256:
        return _patch_options_base(source)
    if sha != _LIST_PATCHED_SHA256:
        raise Error('Unsupported HTML assembly for permissions serializer patch')
    resource = source[_PERMISSIONS_OFFSET:_PERMISSIONS_OFFSET + _PERMISSIONS_SIZE]
    if (hashlib.sha256(resource).hexdigest() != _PERMISSIONS_ORIGINAL or
            resource.count(_PERMISSIONS_ANCHOR) != 1):
        raise Error('Unexpected permissions resource')
    updated = resource.replace(_PERMISSIONS_ANCHOR, _PERMISSIONS_HOOK + _PERMISSIONS_ANCHOR)
    # Reclaim indentation only. Retain copyright, comments, newlines and PE/IL layout.
    updated = re.sub(rb'(?m)^ +', b'', updated)
    if len(updated) > _PERMISSIONS_SIZE:
        raise Error('Permissions serializer exceeds its resource')
    updated = updated.ljust(_PERMISSIONS_SIZE, b' ')
    if hashlib.sha256(updated).hexdigest() != _PERMISSIONS_PATCHED:
        raise Error('Unexpected permissions resource output')
    output = source[:_PERMISSIONS_OFFSET] + updated + source[_PERMISSIONS_OFFSET + _PERMISSIONS_SIZE:]
    if hashlib.sha256(output).hexdigest() != _PERMISSIONS_ASSEMBLY_SHA256:
        raise Error('Unexpected permissions assembly output')
    return _patch_options_base(output)


def _patch_source_list_base(source):
    """Bounded upgrade from the previous supported HTML recipe, also used locally."""
    sha = hashlib.sha256(source).hexdigest()
    if sha == _UI_BASE_SHA256:
        return source
    if sha == _PERMISSIONS_ASSEMBLY_SHA256:
        return _patch_options_base(source)
    if sha == _LIST_PATCHED_SHA256:
        return _patch_permissions_base(source)
    if sha != _CREDENTIALS_PATCHED_SHA256:
        raise Error('Unsupported HTML assembly for data source list patch')
    resource = source[_SOURCES_OFFSET:_SOURCES_OFFSET + _SOURCES_SIZE]
    if (hashlib.sha256(resource).hexdigest() != _SOURCES_ORIGINAL or
            resource.count(_SOURCES_SHOW) != 1 or any(resource.count(c) != 1 for c in _SOURCES_COMMENTS)):
        raise Error('Unexpected data source list resource')
    updated = resource.replace(_SOURCES_SHOW, _SOURCES_SHOW + _SOURCES_HOOK)
    for comment in _SOURCES_COMMENTS:
        updated = updated.replace(comment, b'')
    if len(updated) > _SOURCES_SIZE:
        raise Error('Data source list hook exceeds its resource')
    updated = updated.ljust(_SOURCES_SIZE, b' ')
    if hashlib.sha256(updated).hexdigest() != _SOURCES_PATCHED:
        raise Error('Unexpected data source list resource output')
    output = source[:_SOURCES_OFFSET] + updated + source[_SOURCES_OFFSET + _SOURCES_SIZE:]
    if hashlib.sha256(output).hexdigest() != _LIST_PATCHED_SHA256:
        raise Error('Unexpected data source list assembly output')
    return _patch_permissions_base(output)


def _patch_ui_base(source):
    """Change two supported embedded JS resources, retaining PE/IL layout."""
    if hashlib.sha256(source).hexdigest() in _SHIFTED_UI_BUILDS:
        return _patch_shifted_ui_base(source)
    if hashlib.sha256(source).hexdigest() != UI_ORIGINAL_SHA256:
        raise Error('Unsupported legacy HTML assembly; no patch produced')
    resource = source[_RESOURCE_OFFSET:_RESOURCE_OFFSET + _RESOURCE_SIZE]
    if resource.count(_ANCHOR) != 1 or resource.count(_REMOVED_COMMENT) != 1:
        raise Error('Unexpected legacy HTML resource; no patch produced')
    updated = resource.replace(_ANCHOR, _HOOK).replace(_REMOVED_COMMENT, b'')
    if len(updated) > _RESOURCE_SIZE:
        raise Error('Legacy HTML hook exceeds its resource')
    output = (source[:_RESOURCE_OFFSET] + updated.ljust(_RESOURCE_SIZE, b' ') +
              source[_RESOURCE_OFFSET + _RESOURCE_SIZE:])
    if len(output) != len(source) or hashlib.sha256(output).hexdigest() != _TEXT_OVERFLOW_SHA256:
        raise Error('Unexpected legacy HTML patch result; no patch produced')
    # Error display can size the credential sidebar before the floating dialog
    # gets its final width, and the inline height then survives the synchronous
    # sizing pass. Re-run the dialog's own sizing one tick after showDialog,
    # only when the credential challenge is present. Other dialogs are untouched.
    resource = output[_DIALOG_OFFSET:_DIALOG_OFFSET + _DIALOG_SIZE]
    if resource.count(_SHOW) != 1 or any(resource.count(c) != 1 for c in _DIALOG_COMMENTS):
        raise Error('Unexpected floating dialog resource; no patch produced')
    updated = resource.replace(_SHOW, _SHOW + _DIALOG_HOOK)
    for comment in _DIALOG_COMMENTS:
        updated = updated.replace(comment, b'')
    if len(updated) > _DIALOG_SIZE:
        raise Error('Legacy dialog sizing hook exceeds its resource')
    output = (output[:_DIALOG_OFFSET] + updated.ljust(_DIALOG_SIZE, b' ') +
              output[_DIALOG_OFFSET + _DIALOG_SIZE:])
    if len(output) != len(source) or hashlib.sha256(output).hexdigest() != _CREDENTIALS_PATCHED_SHA256:
        raise Error('Unexpected legacy HTML patch result; no patch produced')
    return _patch_source_list_base(output)


def _patch_shifted_ui_base(source):
    """Port unchanged, hash-verified resources to their exact build locations."""
    if hashlib.sha256(source).hexdigest() not in _SHIFTED_UI_BUILDS:
        raise Error('Unsupported versioned legacy HTML assembly; no patch produced')
    shift, expected = _SHIFTED_UI_BUILDS[hashlib.sha256(source).hexdigest()]
    result = _shift_resources(source, shift)
    if len(result) != len(source) or hashlib.sha256(result).hexdigest() != expected:
        raise Error('Unexpected versioned legacy HTML assembly output')
    return result


def _shift_resources(source, shift):
    # All five original resources are byte-identical to 2.158. The PE layout
    # shifts them by +256 in 2.159.883.0, +328 in 2.159.1231.0, -704 in 2.160 and
    # -1193 in 2.161.732.0.
    # Check original and patched resource contents, retain their lengths, and
    # let the caller verify the complete resulting assembly.
    output = bytearray(source)
    def replace(offset, size, original, patched, transform):
        start = offset + shift
        resource = source[start:start + size]
        if hashlib.sha256(resource).hexdigest() != original:
            raise Error('Unexpected versioned legacy HTML resource')
        updated = transform(resource)
        if len(updated) > size:
            raise Error('Versioned legacy HTML hook exceeds its resource')
        updated = updated.ljust(size, b' ')
        if hashlib.sha256(updated).hexdigest() != patched:
            raise Error('Unexpected versioned legacy HTML resource output')
        output[start:start + size] = updated

    def dialog(resource):
        result = resource.replace(_SHOW, _SHOW + _DIALOG_HOOK)
        for comment in _DIALOG_COMMENTS:
            result = result.replace(comment, b'')
        return result

    def sources(resource):
        result = resource.replace(_SOURCES_SHOW, _SOURCES_SHOW + _SOURCES_HOOK)
        for comment in _SOURCES_COMMENTS:
            result = result.replace(comment, b'')
        return result

    replace(_RESOURCE_OFFSET, _RESOURCE_SIZE,
            'deedba82f5ce4561bb40063cf2219e38f3f9f96303da91362552108c3939b168',
            '6c05b21b9adc132ed6d7eee0c368e9c43b6e1795f4ebdddf772ad78f2dd124b5',
            lambda r: r.replace(_ANCHOR, _HOOK).replace(_REMOVED_COMMENT, b''))
    replace(_DIALOG_OFFSET, _DIALOG_SIZE,
            '56a955a27fe1e4e6a4d6efe1d1c0cee76da50dd699bdf0daac1b4a79b22cbcce',
            '2614976e4a4aca69ac1dade2ea8988978b5cf3234668e32088bc49607434adc2', dialog)
    replace(_SOURCES_OFFSET, _SOURCES_SIZE, _SOURCES_ORIGINAL, _SOURCES_PATCHED, sources)
    replace(_PERMISSIONS_OFFSET, _PERMISSIONS_SIZE, _PERMISSIONS_ORIGINAL, _PERMISSIONS_PATCHED,
            lambda r: re.sub(rb'(?m)^ +', b'', r.replace(_PERMISSIONS_ANCHOR, _PERMISSIONS_HOOK + _PERMISSIONS_ANCHOR)))
    replace(_OPTIONS_OFFSET, _OPTIONS_SIZE, _OPTIONS_ORIGINAL, _OPTIONS_PATCHED,
            lambda r: re.sub(rb'(?m)^ +', b'', r.replace(_OPTIONS_ANCHOR, _OPTIONS_HOOK)))
    return bytes(output)



def _scroll_builds():
    # The Options recipe's output of each build with this step: (resource shift, complete output).
    return {options_layout.PATCHED['2.161.732.0']: (-1193, UI_2161_PATCHED_SHA256),
            options_layout.PATCHED['2.160.1233.0']: (-704, UI_2160_1233_PATCHED_SHA256),
            _UI_2159_1231_OPTIONS_SHA256: (_SHIFTED_UI_BUILDS[UI_2159_1231_ORIGINAL_SHA256][0],
                                           UI_2159_1231_PATCHED_SHA256),
            _UI_2160_OPTIONS_SHA256: (_SHIFTED_UI_BUILDS[UI_2160_ORIGINAL_SHA256][0], UI_2160_PATCHED_SHA256)}


def _patch_sources_scroll(source):
    """Stop the Data source settings body from scrolling, in 2.159.1231.0 and 2.160.1151.0.

    The complete output was verified for those builds. 2.158.1177.0 and
    2.159.883.0 were not available for it and keep the output of the Options recipe.
    """
    builds = _scroll_builds()
    sha = hashlib.sha256(source).hexdigest()
    if sha not in builds:
        return source
    shift, expected = builds[sha]
    start = _SOURCES_OFFSET + shift
    resource = source[start:start + _SOURCES_SIZE]
    if (hashlib.sha256(resource).hexdigest() != _SOURCES_PATCHED or
            resource.count(_SOURCES_SHOW) != 1):
        raise Error('Unexpected data source list resource for the scroll bar patch')
    # The hook takes the place of padding left by the source list recipe.
    updated = resource.rstrip(b' ').replace(_SOURCES_SHOW, _SOURCES_SCROLL_HOOK + _SOURCES_SHOW)
    if len(updated) > _SOURCES_SIZE:
        raise Error('Data source scroll bar hook exceeds its resource')
    updated = updated.ljust(_SOURCES_SIZE, b' ')
    if hashlib.sha256(updated).hexdigest() != _SOURCES_SCROLL_PATCHED:
        raise Error('Unexpected data source scroll bar resource output')
    output = source[:start] + updated + source[start + _SOURCES_SIZE:]
    if len(output) != len(source) or hashlib.sha256(output).hexdigest() != expected:
        raise Error('Unexpected data source scroll bar assembly output')
    return output


def _complete(source, recipe):
    sha = hashlib.sha256(source).hexdigest()
    if sha in (UI_2159_1231_PATCHED_SHA256, UI_2160_PATCHED_SHA256, UI_2160_1233_PATCHED_SHA256,
               UI_2161_PATCHED_SHA256):
        return source
    if sha in options_layout.BASELINES or sha in options_layout.PATCHED.values():
        return _patch_sources_scroll(options_layout.patch(source))
    return _patch_sources_scroll(options_layout.patch(recipe(source)))


def patch_ui(source):
    return _complete(source, _patch_ui_base)


def patch_ui_2159(source):
    if hashlib.sha256(source).hexdigest() not in (
            UI_2159_ORIGINAL_SHA256, _UI_2159_BASE_SHA256, UI_2159_PATCHED_SHA256,
            UI_2159_1231_ORIGINAL_SHA256, _UI_2159_1231_BASE_SHA256, _UI_2159_1231_OPTIONS_SHA256,
            UI_2159_1231_PATCHED_SHA256):
        raise Error('Unsupported 2.159 legacy HTML assembly; no patch produced')
    return _complete(source, _patch_shifted_ui_base)


def patch_options(source):
    return _complete(source, _patch_options_base)


def patch_permissions(source):
    return _complete(source, _patch_permissions_base)


def patch_source_list(source):
    return _complete(source, _patch_source_list_base)


def register(prefix, runtime, log):
    # wineboot deliberately disables mshtml during .NET bootstrap. Its COM
    # classes can exist while its INF protocol/MIME registrations are missing.
    # Register both installed Wine implementations, never a downloaded IE DLL.
    env = wine_env(prefix)
    env['WINEDLLOVERRIDES'] += ';mshtml=b'
    wine = Path(runtime) / 'bin/wine'
    for directory in ('system32', 'syswow64'):
        run([wine, 'C:\\windows\\' + directory + '\\regsvr32.exe', '/s',
             'C:\\windows\\' + directory + '\\mshtml.dll'], env=env, log=log)
    # Read the live registry: Wine may not have flushed its text files yet.
    for key, expected in REGISTRATIONS.items():
        output = run([wine, 'reg.exe', 'query', 'HKCR\\' + key, '/v', 'CLSID'],
                     env=env)
        if not re.search(r'\bCLSID\s+REG_SZ\s+' + re.escape(expected) + r'\s*$',
                         output, re.IGNORECASE | re.MULTILINE):
            raise Error('Legacy HTML registration failed: ' + key)


def missing_registrations(prefix):
    """Inspect persisted Wine registry files without starting a Wine session."""
    values = {}
    for filename in ('system.reg', 'user.reg'):
        current = None
        for line in (Path(prefix) / filename).read_text().splitlines():
            if line.startswith('['):
                current = line[1:line.index(']')].replace('\\\\', '\\').casefold()
            elif current is not None:
                match = re.fullmatch(r'"CLSID"="([^"]*)"', line, re.IGNORECASE)
                if match:
                    values[current] = match.group(1).casefold()
    return [key for key, expected in REGISTRATIONS.items()
            if values.get(('Software\\Classes\\' + key).casefold()) != expected.casefold()]
