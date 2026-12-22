# SPDX-License-Identifier: GPL-3.0-or-later
"""The record of the active managed installation, as active.json describes it.

Installation.load is the only reader of active.json; provision.activate writes
it. The record checks that its profile and runtime lie inside the managed data
directory and derives what callers used to rebuild from the raw file: the
Wine prefix, the Desktop bin folder, the PE section cache and the Desktop version.
"""
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Mapping, Optional

from . import builds
from .common import Error, check_digest, read_json
from .wine import BIN, Prefix  # BIN re-exported for tools and tests


def pe_cache_dir(cache, prefix):
    """The PE section cache of one profile, inside the user's cache directory."""
    return Path(cache) / 'pe' / Path(prefix).name


def desktop_version(recorded, runtime):
    """The Desktop version of an installation: recorded, else its runtime's, else the first build."""
    if recorded:
        return recorded
    manifest = read_json(Path(runtime) / 'runtime.json')
    return manifest.get('sources', {}).get('powerbi', {}).get('version', builds.FALLBACK)


@dataclass(frozen=True)
class Installation:
    prefix: Path
    runtime: Path
    patches: Mapping[str, str]  # installed file name -> SHA-256 after patching
    runtime_sha256: str
    cache: Path  # the user's cache directory (Paths.cache)
    # Absent from installations made by the first releases.
    powerbi_version: Optional[str] = None
    recipe_id: Optional[str] = None

    def __post_init__(self):
        object.__setattr__(self, 'prefix', Path(self.prefix))
        object.__setattr__(self, 'runtime', Path(self.runtime))
        object.__setattr__(self, 'cache', Path(self.cache))
        object.__setattr__(self, 'patches', MappingProxyType(dict(self.patches)))

    @classmethod
    def load(cls, paths):
        """The validated record in paths.active; every release wrote these keys."""
        raw = read_json(paths.active)
        try:
            for key, base in [('prefix', paths.data/'profiles'), ('runtime', paths.data/'runtimes')]:
                directory = Path(raw[key])
                if not directory.is_absolute() or not directory.resolve().is_relative_to(base.resolve()):
                    raise Error('Invalid managed installation path')
            return cls(raw['prefix'], raw['runtime'], raw['patches'], raw['runtime_sha256'], paths.cache,
                       raw.get('powerbi_version'), raw.get('recipe_id'))
        except (KeyError, TypeError, ValueError, AttributeError):
            # A hand-edited or truncated file: callers handle Error only.
            raise Error('Cannot read metadata: ' + str(paths.active)) from None

    @property
    def wine(self):
        return Prefix(self.prefix, self.runtime)

    @property
    def bin(self):
        return self.prefix / BIN

    @property
    def pe_cache(self):
        return pe_cache_dir(self.cache, self.prefix)

    def desktop_version(self):
        """The recorded Desktop version, else its runtime's."""
        return desktop_version(self.powerbi_version, self.runtime)

    def verify_patches(self):
        """Raise ChecksumError unless every patched file still has its recorded hash."""
        for name, sha in self.patches.items():
            check_digest(self.bin / name, sha)
