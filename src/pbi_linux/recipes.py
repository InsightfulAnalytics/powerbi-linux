# SPDX-License-Identifier: GPL-3.0-or-later
"""Exact Desktop installer identities; runtime and app versions are independent."""
from .common import Error

POWERBI = {
    '2.158.1177.0': {
        'version': '2.158.1177.0',
        'sha256': '4924187834d34605c3046f01b876fba6a2cf36f864c36d16fd52c3f17a21009c',
    },
    # Microsoft replaced this build at its unversioned download URL on
    # November 2, 2026; it stays accepted as a local installer.
    '2.159.883.0': {
        'version': '2.159.883.0',
        'sha256': '5412131d1f5d535e42358cb6d496703c3c0cdf9267779ac9220171f58ce20cdd',
    },
    '2.159.1231.0': {
        'version': '2.159.1231.0',
        'sha256': '55e8ee44aa908d75edaed4bdb1a34863f41c047951f3724f298486fe07049f2d',
    },
    '2.160.1151.0': {
        'version': '2.160.1151.0',
        'sha256': '89ace9881d43a350e205c93da9681a8211a521b2ccd63211e1baf6020efdcb85',
    },
    '2.160.1233.0': {
        'version': '2.160.1233.0',
        'sha256': '4d1086913bf1ba515d0208b4694f643e86bb2dbbe2765ecf4b5a189fc4ad1871',
        'url': 'https://download.microsoft.com/download/8/8/0/880BCA75-79DD-466A-927D-1ABF1F5454B0/PBIDesktopSetup-2026-11_x64.exe',
    },
    # December 2026. Accepted as an exact local installer; the default download
    # stays 2.160.1233.0 until a release pins this build.
    '2.161.732.0': {
        'version': '2.161.732.0',
        'sha256': 'bead7c4e7a3228b919be43c30100dd9d6c58c20ad3518a268d4cfacb4cc2a09c',
    },
}


def powerbi(version):
    if version not in POWERBI:
        raise Error('The installed Power BI recipe differs from supported project recipes; use the matching project release')
    return dict(POWERBI[version])


def installer(checksum, default):
    if checksum == default['sha256']:
        return dict(default)
    for entry in POWERBI.values():
        if entry['sha256'] == checksum:
            return dict(entry)
    raise Error('Unsupported Power BI installer; no matching guarded recipe')
