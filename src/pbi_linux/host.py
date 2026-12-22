# SPDX-License-Identifier: GPL-3.0-or-later
"""What the computer must provide: doctor reports every check, open requires its subset.

One list, so doctor and open cannot disagree on what a check means (they kept
their own copies of the Wayland socket rule). Every input has a real default and
tests pass fakes: the environment, os-release text, the machine name, which(),
the library loader and the systemctl runner.
"""
import ctypes
import os
from pathlib import Path
import shutil
import subprocess
from typing import NamedTuple
from . import platforms
from .common import Error


class Check(NamedTuple):
    name: str
    ok: bool
    detail: str


TOOLS = ('systemd-run', 'ntlm_auth', 'cabextract')
LIBRARIES = ('libvulkan.so.1', 'libodbc.so.2')
# Doctor's report order.
DOCTOR_CHECKS = ('distribution', 'architecture', 'wayland', *TOOLS, *LIBRARIES, 'user-service-manager')
# What open checks before it starts a session, in this order.
LAUNCH_CHECKS = ('distribution', 'architecture', 'wayland', 'ntlm_auth')
# open's wording where doctor's detail is a value or a label rather than an instruction.
LAUNCH_ERRORS = {'architecture': 'Only x86_64 is supported',
                 'wayland': 'A native Wayland desktop session is required'}


def wayland_socket(environ):
    """The compositor socket Wine would connect to, or None when there is none.

    libwayland reads a relative name only inside an absolute XDG_RUNTIME_DIR; an
    empty one must not turn the lookup into the working directory.
    """
    display, runtime = environ.get('WAYLAND_DISPLAY', ''), environ.get('XDG_RUNTIME_DIR', '')
    if display.startswith('/'):
        socket = Path(display)
    elif display and runtime.startswith('/'):
        socket = Path(runtime) / display
    else:
        return None
    return socket if socket.is_socket() else None


def checks(names=DOCTOR_CHECKS, environ=None, os_release=None, machine=None, which=None, load=None, run=None):
    """Yield the named checks in order; lazily, so require stops at the first failure."""
    environ = os.environ if environ is None else environ
    info = platforms.release(os_release)
    machine = os.uname().machine if machine is None else machine
    which, load, run = which or shutil.which, load or ctypes.CDLL, run or subprocess.run
    for name in names:
        if name == 'distribution':
            yield Check(name, *platforms.status(info))
        elif name == 'architecture':
            yield Check(name, machine == 'x86_64', machine)
        elif name == 'wayland':
            yield Check(name, wayland_socket(environ) is not None, 'Native Wayland session required')
        elif name in TOOLS:
            ok = bool(which(name))
            yield Check(name, ok, platforms.ntlm_help(info) if name == 'ntlm_auth' and not ok
                        else name + ' must be installed')
        elif name in LIBRARIES:
            try:
                load(name)
                ok = True
            except OSError:
                ok = False
            yield Check(name, ok, 'Host library is available' if ok else
                        'Install the project package with DNF, APT or pacman to resolve dependencies')
        elif name == 'user-service-manager':
            try:
                ok = run(['systemctl', '--user', 'show-environment'], capture_output=True, timeout=5).returncode == 0
            except (OSError, subprocess.SubprocessError):
                ok = False  # No systemctl, or a user manager that does not answer.
            yield Check(name, ok, 'A working systemd user session is required')
        else:
            raise ValueError('Unknown host check: ' + name)


def require(**inputs):
    """Raise open's error for the first launch check that fails."""
    for check in checks(LAUNCH_CHECKS, **inputs):
        if not check.ok:
            raise Error(LAUNCH_ERRORS.get(check.name, check.detail))
