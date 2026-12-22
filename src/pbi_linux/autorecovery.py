# SPDX-License-Identifier: GPL-3.0-or-later
"""Let the Auto recovery dialog's OK button close Desktop.

Closing Desktop while recovered files that were never opened remain in
AutoRecovery shows the legacy HTML dialog "Auto recovery". OK asks the page for
its view model. This one has no getJSON, so KoFloatingDialog falls back to
ko.toJSON, which also walks the inherited, enumerable `_typedHost` getter into
the .NET host object. Wine's JScript enumerates that object's members and reads
`performance.mark` as a property: DISP_E_BADPARAMCOUNT (0x8002000e). The
exception ends the OK handler, so the dialog stays open. Cancel cancels the
close, and the next close shows the dialog again: Desktop cannot be closed.

The fix gives the view model a getJSON that serializes plain values only: the
description and the radio group's name, label and state. The host reads only
that state ("delete" removes the files); its original handlers stay in control.
"""
import re
from . import splice


RESOURCE = splice.Resource(
    'Auto recovery dialog', marker=b'var AutoRecoveryKeepOrDeleteDialog;\r\n', marker_offset=689, size=2290,
    original='a86f3f8f709618708de4e227f0dd18aea3af6e5cc3737b2aa3904e035c661515',
    patched='511d75f7e93b5f34364dd84d5b55d5d97ad6c707b5f7d185f2d61104adbbb1ce', prefixed=False)
_ANCHOR = b'    AutoRecoveryKeepOrDeleteDialog.ViewModel = ViewModel;\r\n'
_HOOK = (
    b'ViewModel.prototype.getJSON=function(){var g=this.keepOrDeleteRecoveredFilesRadioGroup;'
    b'return JSON.stringify({dialogDescriptionText:this.dialogDescriptionText,'
    b'keepOrDeleteRecoveredFilesRadioGroup:{name:g.name,groupLabel:g.groupLabel,state:g.state()}});};\r\n'
)
_SOURCE_MAP = (
    b'//# sourceMappingURL=C:/__w/1/s/private/Product/PowerBI/ClientWindows/Web/ts/'
    b'FloatingDialog/AutoRecoveryKeepOrDeleteDialog.js.map'
)


def _transform(resource):
    splice.once(resource, _ANCHOR, _SOURCE_MAP)
    # Room for the hook: the indentation below the name marker (so the marker
    # keeps its offset) and the source map comment. The copyright notice, the
    # other comments and the line breaks stay.
    marker = RESOURCE.marker_offset
    body = resource[marker:].replace(_ANCHOR, _HOOK + _ANCHOR).replace(_SOURCE_MAP, b'')
    return resource[:marker] + re.sub(rb'(?m)^ +', b'', body)


def patched(source):
    """True when the dialog's view model serializes plain values only."""
    return RESOURCE.applied(source)


def patch_windows(source):
    """Patch the dialog script in place without changing PE or resource sizes.

    The caller has verified the whole Desktop assembly against its recipe; this
    also requires the exact original (or already patched) resource contents.
    """
    return RESOURCE.patch(source, _transform)
