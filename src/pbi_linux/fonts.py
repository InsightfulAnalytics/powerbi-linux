# SPDX-License-Identifier: GPL-3.0-or-later
"""Give DirectWrite the Segoe UI that Windows has, from Desktop's own copy.

Report text asks for "Segoe UI" by name. Windows has it; a Wine prefix does
not, and WebView2 (DirectWrite) then drew slicers, text boxes and every custom
visual in Wine's Tahoma. The Selawik replacement in the setup recipe reaches
GDI only: Wine's DirectWrite reads fonts from the registry's Fonts key, and a
replacement needs its target there.

Desktop ships Segoe UI for its web canvas (WebView2Resources/minerva/fonts),
with an empty family name. Setup writes local copies under the names Windows
gives these faces and registers them. Only files whose checksums are known are
read; the copies never leave the prefix.
"""
import hashlib
import struct
from pathlib import Path

from .common import Error

BUNDLE = Path('drive_c/Program Files/Microsoft Power BI Desktop/bin/WebView2Resources/minerva/fonts')
FONTS = Path('drive_c/windows/Fonts')
FONTS_KEY = r'HKLM\Software\Microsoft\Windows NT\CurrentVersion\Fonts'

# Desktop 2.159.1231.0 and 2.160.1151.0 ship the same five files.
KNOWN_SOURCES = {
    'SegoeUI-Regular-final.ttf': 'c147c2ec76a8ab8bd5082f1f4d3f80a43c689165cb164cdd812e44048fe38708',
    'SegoeUI-Bold-final.ttf': 'ba9aca3262cf60e13a8a4da1ab44df8b7e179e50632d7ddf718c9bd1eec34d33',
    'SegoeUI-Light-final.ttf': '87aa20ac8c4a9b7666a1c854b6224f6018689e506fef5d008bdc2ba133f2030e',
    'SegoeUI-SemiLight-final.ttf': '2d508a6e8979bba74b6fdf804c01a09a620c781e0fea73a8eefda904f5bcab25',
    'SegoeUI-SemiBold-final.ttf': '7b9400787c7c975567eccdf0ed21b55b27aceeaec3484a644ebe9421e55cd783',
}

# Windows' file and registry names. The three extra weights keep their own
# family (nameID 1, for GDI) and join "Segoe UI" through the typographic
# family (nameID 16/17), which DirectWrite reads first.
FACES = (
    # source, target, registry value, family, subfamily, typographic subfamily, full name, PostScript name
    ('SegoeUI-Regular-final.ttf', 'segoeui.ttf', 'Segoe UI (TrueType)',
     'Segoe UI', 'Regular', None, 'Segoe UI', 'SegoeUI'),
    ('SegoeUI-Bold-final.ttf', 'segoeuib.ttf', 'Segoe UI Bold (TrueType)',
     'Segoe UI', 'Bold', None, 'Segoe UI Bold', 'SegoeUI-Bold'),
    ('SegoeUI-Light-final.ttf', 'segoeuil.ttf', 'Segoe UI Light (TrueType)',
     'Segoe UI Light', 'Regular', 'Light', 'Segoe UI Light', 'SegoeUI-Light'),
    ('SegoeUI-SemiLight-final.ttf', 'segoeuisl.ttf', 'Segoe UI Semilight (TrueType)',
     'Segoe UI Semilight', 'Regular', 'Semilight', 'Segoe UI Semilight', 'SegoeUI-Semilight'),
    ('SegoeUI-SemiBold-final.ttf', 'seguisb.ttf', 'Segoe UI Semibold (TrueType)',
     'Segoe UI Semibold', 'Regular', 'Semibold', 'Segoe UI Semibold', 'SegoeUI-Semibold'),
)

# Name IDs rewritten: family, subfamily, unique ID, full name, PostScript name,
# typographic family and subfamily, WWS family and subfamily.
RENAMED_IDS = {1, 2, 3, 4, 6, 16, 17, 21, 22}
OS2_FSSELECTION = 62
HEAD_CHECKSUM_ADJUSTMENT = 8
HEAD_MAC_STYLE = 44


def _checksum(data):
    data += b'\0' * (-len(data) % 4)
    return sum(struct.unpack('>%dI' % (len(data) // 4), data)) & 0xFFFFFFFF


def read_tables(data):
    try:
        version, count = struct.unpack_from('>IH', data, 0)
        if version not in (0x00010000, 0x74727565):
            raise Error('Not a TrueType font')
        tables = {}
        for i in range(count):
            tag, _, offset, length = struct.unpack_from('>4sIII', data, 12 + 16 * i)
            if offset + length > len(data):
                raise Error('Truncated font table')
            tables[tag] = data[offset:offset + length]
    except struct.error as exc:
        raise Error('Truncated font') from exc
    for tag in (b'head', b'name', b'OS/2'):
        if tag not in tables:
            raise Error('Font has no %s table' % tag.decode())
    return version, tables


def read_names(table):
    """Return {(platform, encoding, language, name id): raw bytes}."""
    _, count, storage = struct.unpack_from('>HHH', table, 0)
    names = {}
    for i in range(count):
        platform, encoding, language, name_id, length, offset = struct.unpack_from('>6H', table, 6 + 12 * i)
        names[(platform, encoding, language, name_id)] = table[storage + offset:storage + offset + length]
    return names


def build_names(records):
    keys = sorted(records)
    header = struct.pack('>HHH', 0, len(keys), 6 + 12 * len(keys))
    entries, storage = b'', b''
    for key in keys:
        value = records[key]
        entries += struct.pack('>6H', *key, len(value), len(storage))
        storage += value
    return header + entries + storage


def write_font(version, tables):
    tags = sorted(tables)
    power = 1
    while power * 2 <= len(tags):
        power *= 2
    header = struct.pack('>IHHHH', version, len(tags), power * 16, power.bit_length() - 1,
                         len(tags) * 16 - power * 16)
    offset = len(header) + 16 * len(tags)
    directory, body, head = b'', b'', 0
    for tag in tags:
        data = tables[tag]
        if tag == b'head':
            head = offset + len(body)
        directory += struct.pack('>4sIII', tag, _checksum(data), offset + len(body), len(data))
        body += data + b'\0' * (-len(data) % 4)
    font = bytearray(header + directory + body)
    struct.pack_into('>I', font, head + HEAD_CHECKSUM_ADJUSTMENT, (0xB1B0AFBA - _checksum(bytes(font))) & 0xFFFFFFFF)
    return bytes(font)


def rename(data, family, subfamily, typographic, full_name, postscript):
    """Return the font with Windows' names for this face, as Windows writes them."""
    version, tables = read_tables(data)
    records = {key: value for key, value in read_names(tables[b'name']).items()
               if key[3] not in RENAMED_IDS and key[2] < 0x8000}
    values = {1: family, 2: subfamily, 3: full_name + '; local copy from Power BI Desktop',
              4: full_name, 6: postscript}
    if typographic:
        values.update({16: 'Segoe UI', 17: typographic})
    for name_id, value in values.items():
        records[(3, 1, 0x409, name_id)] = value.encode('utf-16-be')
        records[(1, 0, 0, name_id)] = value.encode('mac_roman')
    tables[b'name'] = build_names(records)
    bold = subfamily == 'Bold'
    os2 = bytearray(tables[b'OS/2'])
    selection = struct.unpack_from('>H', os2, OS2_FSSELECTION)[0] & ~0b1100001
    struct.pack_into('>H', os2, OS2_FSSELECTION, selection | (0b100000 if bold else 0b1000000))
    tables[b'OS/2'] = bytes(os2)
    head = bytearray(tables[b'head'])
    struct.pack_into('>I', head, HEAD_CHECKSUM_ADJUSTMENT, 0)
    struct.pack_into('>H', head, HEAD_MAC_STYLE, 1 if bold else 0)
    tables[b'head'] = bytes(head)
    tables.pop(b'DSIG', None)  # a signature no longer matches renamed tables
    return write_font(version, tables)


def copies(bundle):
    """Windows-named copies of Desktop's Segoe UI, or None if any source is missing or unknown."""
    result = []
    for source, target, value, family, subfamily, typographic, full_name, postscript in FACES:
        path = Path(bundle) / source
        if not path.is_file():
            return None
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != KNOWN_SOURCES[source]:
            return None
        result.append((target, value, rename(data, family, subfamily, typographic, full_name, postscript)))
    return result


def install(prefix, register):
    """Install Segoe UI for DirectWrite; register(value, file) writes one Fonts key value.

    Returns False, changing nothing, when Desktop's copy is missing or unknown;
    the Selawik replacement then stays the only Segoe UI stand-in.
    """
    faces = copies(Path(prefix) / BUNDLE)
    if faces is None:
        return False
    fonts = Path(prefix) / FONTS
    fonts.mkdir(parents=True, exist_ok=True)
    for target, value, data in faces:
        (fonts / target).write_bytes(data)
        register(value, target)
    return True
