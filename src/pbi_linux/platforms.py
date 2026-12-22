# SPDX-License-Identifier: GPL-3.0-or-later
"""Explicit desktop targets; distribution ancestry does not imply compatibility."""
from pathlib import Path
import shlex


# os-release(5): /etc wins; /usr/lib is read only when it is missing. Neither
# file means an unknown distribution, not a crash in doctor or open.
OS_RELEASE = (Path('/etc/os-release'), Path('/usr/lib/os-release'))


def release(text=None):
    if text is None:
        text = next((file.read_text() for file in OS_RELEASE if file.exists()), '')
    result = {}
    for line in text.splitlines():
        key, separator, value = line.partition('=')
        if separator and key in ('ID', 'VERSION_ID', 'PRETTY_NAME'):
            try:
                words = shlex.split(value, comments=True)
            except ValueError:
                continue
            if len(words) == 1:
                result[key] = words[0]
    return result


def status(info=None):
    info = release() if info is None else info
    name, version = info.get('ID', ''), info.get('VERSION_ID', '')
    if name == 'fedora':
        return True, 'Fedora 44 is the tested target; other Fedora releases are experimental'
    if (name, version) in (('ubuntu', '24.04'), ('ubuntu', '26.04'), ('debian', '13')):
        return True, name.capitalize() + ' ' + version + ' is experimental; compatibility is not certified'
    if name in ARCH:
        return True, ARCH[name] + ' is experimental (rolling release); compatibility is not certified'
    detected = info.get('PRETTY_NAME') or (name + ' ' + version).strip() or 'unknown distribution'
    return False, 'Detected ' + detected + '. Targets: ' + TARGETS


# Rolling releases have no VERSION_ID to pin. Other Arch derivatives are not
# accepted through ID_LIKE; each needs its own native evidence.
ARCH = {'arch': 'Arch Linux', 'omarchy': 'Omarchy'}
TARGETS = ('Fedora 44; experimental Ubuntu 24.04 / 26.04, Debian 13 and '
           'Arch Linux / Omarchy; x86_64 / Wayland')


def ntlm_help(info=None):
    name = (release() if info is None else info).get('ID')
    if name in ('ubuntu', 'debian'):
        return 'Run sudo apt install winbind before opening Power BI'
    if name in ARCH:
        return 'Run sudo pacman -S samba before opening Power BI'
    return 'Install samba-winbind-clients before opening Power BI'
