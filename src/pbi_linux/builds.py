# SPDX-License-Identifier: GPL-3.0-or-later
"""The catalog of exact Power BI Desktop builds this project can patch.

One Build record per Desktop version says everything setup, repair and doctor
need to know about that build: its installer, the four application files the
patches start from, its verified PBIDesktop.exe.config and which corrections
were verified on its assemblies. Supporting a new Desktop build means adding
one record here (plus the resource tables of the patch modules that changed).
Runtime and application versions are independent.
"""
import contextlib
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Mapping, NamedTuple, Optional

from .common import Error
from . import legacy_html

WINDOWS = 'Microsoft.PowerBI.Client.Windows.dll'
SHARED = 'Microsoft.PowerBI.Client.Shared.dll'
SERVER = 'msmdsrv.exe'
UI = 'Microsoft.Mashup.Client.UI.dll'
# The application files every build's patches start from, in patch order.
FILES = (SHARED, WINDOWS, SERVER, UI)


class TokenSite(NamedTuple):
    """Where msmdsrv.exe calls ImpersonateAnonymousToken, and the expected patched file."""
    call_offset: int
    call_bytes: str  # hex
    name_offset: int
    patched_sha256: str


@dataclass(frozen=True)
class Build:
    version: str
    installer_sha256: str
    originals: Mapping[str, str]
    # Microsoft's direct download, only for the build setup downloads itself:
    # the unversioned URL is replaced in place by each new build.
    url: Optional[str] = None
    # The exact PBIDesktop.exe.config the installer writes. Without it the
    # configuration is not changed and launch names the AppDomain manager.
    config_sha256: Optional[str] = None
    # The shared dialog serializers, the Options show call and the Auto
    # recovery dialog were verified against this build's assemblies.
    dialogs_verified: bool = False
    # msmdsrv.exe anonymous-token call site. None keeps the original 2.158
    # offsets in patches.self_token.
    token_site: Optional[TokenSite] = None
    # 2.158 predates per-build email dialog guards; signin checks the whole file.
    signin_file_guard: bool = False

    def __post_init__(self):
        if set(self.originals) != set(FILES):
            raise Error('Incomplete Desktop build record: ' + self.version)
        object.__setattr__(self, 'originals', MappingProxyType(dict(self.originals)))

    def installer(self):
        """The installer entry in runtime/sources.lock.json form; a fresh copy each call."""
        entry = {'version': self.version, 'sha256': self.installer_sha256}
        if self.url:
            entry['url'] = self.url
        return entry


_TOKEN_2159 = TokenSite(1161876, 'ff156e5f2b02488bc8ff154d6b2b02', 48001650,
               '1ef50a9a52da6693ebeaa439da01ca7b2142247b340e90c4eaea579243621d35')
_TOKEN_2160 = TokenSite(1694964, 'ff154e1d2002488bc8ff15fd292002', 47786518,
               'afb47caa540181e90d44ec0570b5e8b19a83fa2f17e5d6bd768d00227269d1e5')
_TOKEN_2161 = TokenSite(1949572, 'ff15b6fa1c02488bc8ff1555081d02', 47821468,
               'ac2d1fdc03c4e433e23942bb8de3f6ca263a77555f746a83b148a6af520a9404')
_SERVER_2159 = '90dd9882dd0ef22c1a49261099021798d1edf4817afff6b336322e7651659495'
_SERVER_2160 = '81b10be9ef3245c9f39647b75c92315007bf59726dbab74f7d49f309392a97bf'
_CONFIG_2160 = 'd9933f4a2e187e24f6bdad1a99aba54220723c759c0bb458fdf7940577251d3a'

# Oldest first. The first entry is the fallback for an unrecognised Desktop assembly.
_RECORDS = (
    Build('2.158.1177.0', '4924187834d34605c3046f01b876fba6a2cf36f864c36d16fd52c3f17a21009c', {
        SHARED: '1dc130d913b92f315b81aa5162e8fa74e8a0279742f988561680111d5189ff78',
        WINDOWS: '5284e48755ca5d0911f8af46650d1aa12a36389f008e6005ac5f188071808cd4',
        SERVER: '7975dcb62edd6e53cc16fe808f66dbf0551cb155069138d68080c4bd32e92a1d',
        UI: legacy_html.UI_ORIGINAL_SHA256,
    }, signin_file_guard=True),
    # Microsoft replaced this build at its unversioned download URL on
    # November 2, 2026; it stays accepted as a local installer. Neither it nor
    # 2.158 can be downloaded any more to check its configuration.
    Build('2.159.883.0', '5412131d1f5d535e42358cb6d496703c3c0cdf9267779ac9220171f58ce20cdd', {
        SHARED: 'b374f445156cea1caf13eabbfc0b03ee8d2179a75039713f0dfc9cad2535c10a',
        WINDOWS: '5c49618814888815ec3649ad2bf7dcf0209de1b3722d30372c126b3ebaf79938',
        SERVER: _SERVER_2159,
        UI: legacy_html.UI_2159_ORIGINAL_SHA256,
    }, token_site=_TOKEN_2159),
    # Rebuilt the three managed assemblies; msmdsrv.exe is unchanged.
    Build('2.159.1231.0', '55e8ee44aa908d75edaed4bdb1a34863f41c047951f3724f298486fe07049f2d', {
        SHARED: '3c4a994c17a3a61396711c6986b2a03f898bca9eb6973b893a91207fc68a99bc',
        WINDOWS: '708f3de4cffe09a0c3aed30db5f0af820c3a7219b7924f0fac062b815d8e6c32',
        SERVER: _SERVER_2159,
        UI: legacy_html.UI_2159_1231_ORIGINAL_SHA256,
    }, config_sha256='1e6ddfd4196e6b8b6accef7fb2d0c21a7bf53daf1199d17059c3856291c60109',
        dialogs_verified=True, token_site=_TOKEN_2159),
    Build('2.160.1151.0', '89ace9881d43a350e205c93da9681a8211a521b2ccd63211e1baf6020efdcb85', {
        SHARED: '4a3637c56291d3b1057ad6c792fd7ef8a0f6e11e9664b1bcf864f38722b027c2',
        WINDOWS: 'd6608ce05d09d0601fd36c99d6a91c606025b369839930b5f55c0a9deffc2f50',
        SERVER: _SERVER_2160,
        UI: legacy_html.UI_2160_ORIGINAL_SHA256,
    }, config_sha256=_CONFIG_2160, dialogs_verified=True, token_site=_TOKEN_2160),
    Build('2.160.1233.0', '4d1086913bf1ba515d0208b4694f643e86bb2dbbe2765ecf4b5a189fc4ad1871', {
        SHARED: 'c4400a29241e9b25003f3a1ae8dc6e21e2be32d2c9cb89dddb4276e96b8f6a9d',
        WINDOWS: '20356063c4f951b9b48fadfeb0f7d385e2ec18bc068fe03e8a4a0117ac685524',
        SERVER: _SERVER_2160,
        UI: legacy_html.UI_2160_1233_ORIGINAL_SHA256,
    }, url='https://download.microsoft.com/download/8/8/0/880BCA75-79DD-466A-927D-1ABF1F5454B0/'
           'PBIDesktopSetup-2026-11_x64.exe',
        config_sha256=_CONFIG_2160, dialogs_verified=True, token_site=_TOKEN_2160),
    # December 2026. Accepted as an exact local installer; the default download
    # stays 2.160.1233.0 until a release pins this build. All four files changed.
    Build('2.161.732.0', 'bead7c4e7a3228b919be43c30100dd9d6c58c20ad3518a268d4cfacb4cc2a09c', {
        SHARED: '089e8279556d9624f2b6671e9e977f37332b884f79baaeafb023132f222ffcd5',
        WINDOWS: 'd7e70eea9888bfb59543d205c3ef185359e152119a83fc8a54568d0803953d27',
        SERVER: '9b5a2cd85948a6d98e9264e446bd078fe591e2f298961bfa314f64125ef79f2c',
        UI: legacy_html.UI_2161_ORIGINAL_SHA256,
    }, config_sha256='4bc806988b7aa2780e1e4e20043ee7d089f950105888e1585265882b5b257158',
        dialogs_verified=True, token_site=_TOKEN_2161),
)
BUILDS = {build.version: build for build in _RECORDS}
# The build an installation without a recorded version (the first releases) has.
FALLBACK = _RECORDS[0].version


def get(version):
    try:
        return BUILDS[version]
    except KeyError:
        raise Error('The installed Power BI recipe differs from supported project recipes; '
                    'use the matching project release') from None


def by_installer(checksum, default):
    """The installer entry for an exact official installer; the default entry first."""
    if checksum == default['sha256']:
        return dict(default)
    for build in BUILDS.values():
        if build.installer_sha256 == checksum:
            return build.installer()
    raise Error('Unsupported Power BI installer; no matching guarded recipe')


def by_desktop_assembly(sha256):
    """The build whose Desktop assembly has this checksum; the fallback build otherwise.

    The fallback's own originals then fail verification for any other assembly.
    """
    for build in BUILDS.values():
        if build.version != FALLBACK and build.originals[WINDOWS] == sha256:
            return build
    return BUILDS[FALLBACK]


def by_server(sha256):
    """The first build with a versioned msmdsrv.exe token site for this file, or None."""
    for build in BUILDS.values():
        if build.token_site and build.originals[SERVER] == sha256:
            return build
    return None


@contextlib.contextmanager
def override(version, **changes):
    """Substitute fields of one record while the context is active; for synthetic tests."""
    original = BUILDS[version]
    BUILDS[version] = replace(original, **changes)
    try:
        yield BUILDS[version]
    finally:
        BUILDS[version] = original
