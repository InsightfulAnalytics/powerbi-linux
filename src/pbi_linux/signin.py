# SPDX-License-Identifier: GPL-3.0-or-later
"""Keep native UI objects out of the email dialog's serialized view model."""
import hashlib
from pathlib import Path
import shutil
from .common import Error
from . import splice
from .wine import COMPILER, windows_path


WINDOWS_ORIGINAL_SHA256 = '5284e48755ca5d0911f8af46650d1aa12a36389f008e6005ac5f188071808cd4'
RESOURCE = splice.Resource(
    'email dialog', marker=b'var EnterEmailDialog;\r\n', marker_offset=565, size=3577,
    original='7c763aa03488af892735911041a2055c7d06ab7baba2e1bda4048a600e1d75a4',
    patched='1a8e6ddf7d8ae832cd0883b9fb64771469b4a93a04f686e6166605d5d491c436', prefixed=False)
_ANCHOR = b'        Object.defineProperty(ViewModel.prototype, "host", {\r\n'
_HOOK = (
    b'        ViewModel.prototype.getJSON=function(){return JSON.stringify({'
    b'email:this.email(),retrySource:this.retrySource,warningMessage:this.warningMessage});};\r\n'
)
_COMMENTS = (
    b'    // When updating, make sure to also update the MessageStatus enum in MessageDetailsDialog.cs.\r\n',
    b'//# sourceMappingURL=C:/__w/1/s/private/Product/PowerBI/ClientWindows/Web/ts/FloatingDialog/EnterEmailDialog.js.map',
)


def _transform(resource):
    # The three fields are the existing EnterEmailViewModel wire contract.
    # Original native validation and authentication handlers remain in control.
    splice.once(resource, _ANCHOR, *_COMMENTS)
    updated = resource.replace(_ANCHOR, _HOOK + _ANCHOR)
    for comment in _COMMENTS:
        updated = updated.replace(comment, b'')
    return updated


def patched(source):
    """True when the email dialog serializes its three wire fields itself."""
    return RESOURCE.applied(source)


def patch_windows(source, expected_sha256=WINDOWS_ORIGINAL_SHA256):
    """Patch a verified local assembly without changing its PE/resource sizes.

    Setup uses the pinned Microsoft original. A bounded local update may pass
    the whole-file hash already verified against its active installation record.
    Both paths additionally require the exact supported resource contents.
    """
    if hashlib.sha256(source).hexdigest() != expected_sha256:
        raise Error('Unsupported Desktop assembly for email dialog patch')
    return RESOURCE.patch(source, _transform)


def configure_browser(wine, env, helpers, log):
    """Select Desktop's supported system-browser flow while the prefix (a wine.Prefix) is idle."""
    source = Path(__file__).resolve().parents[1] / 'helpers/ConfigureSignIn.cs'
    shutil.copy2(source, helpers / source.name)
    wine.run(COMPILER, '/nologo', '/optimize+', '/out:ConfigureSignIn.exe', source.name,
             env=env, cwd=helpers, log=log)
    # The helper resolves LocalApplicationData for the managed prefix's Wine user.
    wine.run(helpers / 'ConfigureSignIn.exe', '--enable', windows_path(wine.bin), env=env, log=log)
