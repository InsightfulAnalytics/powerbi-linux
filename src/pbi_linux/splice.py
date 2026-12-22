# SPDX-License-Identifier: GPL-3.0-or-later
"""Patch one embedded script resource of a .NET assembly in place.

A Resource is found by a unique marker at a known offset inside it, never by a
fixed PE offset: dnlib moves resources when later setup steps rewrite the
assembly. patch() changes only the exact original contents (patched contents
come back unchanged), keeps the resource's size and checks the result's
SHA-256 before splicing it back. The patch modules keep their own markers,
hashes and transforms; this module keeps the rest.
"""
from dataclasses import dataclass
import hashlib
import struct
from .common import Error


class Unexpected(Exception):
    """A transform's script is not the one it was written for."""


def once(resource, *texts):
    """Raise Unexpected unless each text occurs exactly once in the resource."""
    if any(resource.count(text) != 1 for text in texts):
        raise Unexpected


@dataclass(frozen=True)
class Resource:
    name: str  # in error messages: 'Unsupported ' + name + ' resource'
    marker: bytes
    marker_offset: int  # the marker's offset inside the resource
    size: int
    original: str  # SHA-256 of the resource before and after the patch
    patched: str
    # The .NET resource length before the resource must equal size.
    prefixed: bool = True

    def locate(self, source):
        if source.count(self.marker) != 1:
            raise Error('Unsupported ' + self.name + ' resource; no patch produced')
        start = source.index(self.marker) - self.marker_offset
        if (start < (4 if self.prefixed else 0) or start + self.size > len(source) or
                self.prefixed and struct.unpack_from('<I', source, start - 4)[0] != self.size):
            raise Error('Invalid ' + self.name + ' resource offset')
        return start

    def hash(self, source):
        start = self.locate(source)
        return hashlib.sha256(source[start:start + self.size]).hexdigest()

    def applied(self, source):
        return self.hash(source) == self.patched

    def patch(self, source, transform):
        """Apply transform(resource) -> bytes no longer than the resource, padded with spaces."""
        start = self.locate(source)
        resource = source[start:start + self.size]
        sha = hashlib.sha256(resource).hexdigest()
        if sha == self.patched:
            return source
        if sha != self.original:
            raise Error('Unsupported ' + self.name + ' contents; no patch produced')
        try:
            updated = transform(resource)
        except Unexpected:
            raise Error('Unexpected ' + self.name + ' script; no patch produced') from None
        if len(updated) > self.size:
            raise Error(self.name[:1].upper() + self.name[1:] + ' patch exceeds its resource')
        updated = updated.ljust(self.size, b' ')
        if hashlib.sha256(updated).hexdigest() != self.patched:
            raise Error('Unexpected ' + self.name + ' patch output')
        return source[:start] + updated + source[start + self.size:]
