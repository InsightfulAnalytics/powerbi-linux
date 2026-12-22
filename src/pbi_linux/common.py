# SPDX-License-Identifier: GPL-3.0-or-later
"""Filesystem, subprocess and verification primitives shared by the CLI."""
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time

class Error(Exception):
    pass


def digest(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


class ChecksumError(Error):
    pass


def checksum(value):
    """A SHA-256 as typed by a user: surrounding space and upper case are accepted."""
    return (value or '').strip().lower()


def check_digest(path, expected):
    expected = checksum(expected)
    if not re.fullmatch('[a-f0-9]{64}', expected) or digest(path) != expected:
        raise ChecksumError('Checksum verification failed: ' + Path(path).name)


def read_json(path):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError) as exc:
        raise Error('Cannot read metadata: ' + str(path)) from exc


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix='.' + path.name)
    try:
        with os.fdopen(fd, 'w') as out:
            json.dump(value, out, indent=2, sort_keys=True)
            out.write('\n')
            out.flush()
            os.fsync(out.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def installation_token(data):
    data = Path(data).resolve()
    default = (Path.home() / '.local/share/powerbi-linux').resolve()
    return '' if data == default else hashlib.sha256(str(data).encode()).hexdigest()[:16]


class LockBusy(Error):
    """The named lock stayed held by another operation for the whole wait."""

    def __init__(self, name):
        super().__init__('Another ' + name + ' operation is running')
        self.name = name


class Paths:
    def __init__(self):
        home = Path.home()
        # The XDG spec treats an empty variable as unset.
        self.data = Path(os.environ.get('XDG_DATA_HOME') or home / '.local/share') / 'powerbi-linux'
        self.config = Path(os.environ.get('XDG_CONFIG_HOME') or home / '.config') / 'powerbi-linux'
        self.cache = Path(os.environ.get('XDG_CACHE_HOME') or home / '.cache') / 'powerbi-linux'
        self.state = Path(os.environ.get('XDG_STATE_HOME') or home / '.local/state') / 'powerbi-linux'
        token = installation_token(self.data)
        session_name = 'powerbi-linux' + ('-' + token if token else '')
        self.session = Path(os.environ.get('XDG_RUNTIME_DIR') or self.state / 'session') / session_name
        for base in (self.data, self.config, self.cache, self.state, self.session):
            if not base.is_absolute():
                raise Error('XDG directories must be absolute')
        self.settings = self.config / 'settings.json'
        self.active = self.data / 'active.json'
        self.previous = self.data / 'previous.json'
        self.maintenance = self.state / 'maintenance.json'
        self.socket = self.session / 'session.sock'

    def create(self):
        for directory in (self.data, self.config, self.cache, self.state, self.session):
            directory.mkdir(parents=True, exist_ok=True, mode=0o700)

    @contextlib.contextmanager
    def lock(self, name, wait=0):
        """Hold an exclusive lock; wait up to that many seconds for its current holder."""
        self.create()
        with (self.session / (name + '.lock')).open('a') as lock:
            os.chmod(lock.name, 0o600)
            deadline = time.monotonic() + wait
            while True:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError as exc:
                    if time.monotonic() >= deadline:
                        raise LockBusy(name) from exc
                    time.sleep(.05)
            yield


def run(args, *, env=None, cwd=None, timeout=120, log=None, success_codes=(0,)):
    try:
        if log:
            with Path(log).open('ab') as out:
                result = subprocess.run([str(x) for x in args], env=env, cwd=cwd,
                                        stdout=out, stderr=out, timeout=timeout)
        else:
            result = subprocess.run([str(x) for x in args], env=env, cwd=cwd,
                                    text=True, capture_output=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise Error('Command could not complete: ' + Path(str(args[0])).name) from exc
    if result.returncode not in success_codes:
        if log:
            raise Error('Command failed: ' + Path(str(args[0])).name + '; see ' + str(log))
        detail = (result.stderr or '').strip().splitlines()
        raise Error('Command failed: ' + Path(str(args[0])).name + (': ' + detail[-1][:300] if detail else ''))
    return getattr(result, 'stdout', '') or ''


def _profiles(paths):
    """WINEPREFIX values of the managed profiles start with this."""
    return (str(paths.data / 'profiles') + '/').encode()


def wine_processes(paths):
    """PIDs of Wine processes in any managed prefix, including launches outside our broker.

    A shell or script that merely exported WINEPREFIX is not one: only programs
    of a managed runtime or another Wine (wine, wine-preloader, wineserver) count.
    """
    profiles = _profiles(paths)
    runtimes = paths.data / 'runtimes'
    for proc in Path('/proc').iterdir():
        if not proc.name.isdigit():
            continue
        try:
            env = (proc / 'environ').read_bytes().split(b'\0')
            if not any(x.startswith(b'WINEPREFIX=' + profiles) for x in env):
                continue
            exe = Path(os.readlink(proc / 'exe').removesuffix(' (deleted)'))
        except (OSError, PermissionError):
            continue
        if exe.is_relative_to(runtimes) or exe.name.startswith('wine'):
            yield int(proc.name)


def busy(paths):
    return next(wine_processes(paths), None) is not None


def desktop_prefixes(processes=Path('/proc')):
    """The WINEPREFIX of each running PBIDesktop process, whoever started it.

    Desktop starts another Desktop itself for File > Open with a report already
    open, for a recent file and for a restart; the broker never sees those start.
    """
    for process in processes.iterdir():
        if not process.name.isdigit():
            continue
        try:
            # Wine shows the Windows path as the command line; the loader's own
            # arguments (wine PBIDesktop.exe ...) are visible until it does.
            arguments = (process / 'cmdline').read_bytes().split(b'\0')[:2]
            if not any(re.split(rb'[\\/]', value)[-1].lower() == b'pbidesktop.exe' for value in arguments):
                continue
            environment = (process / 'environ').read_bytes().split(b'\0')
        except OSError:
            continue  # Gone, or another user's process.
        for value in environment:
            if value.startswith(b'WINEPREFIX='):
                yield value.removeprefix(b'WINEPREFIX=')


def desktop_running(prefix, processes=Path('/proc')):
    """True while a PBIDesktop process of this prefix exists."""
    return str(prefix).encode() in desktop_prefixes(processes)


def desktop_open(paths, processes=Path('/proc')):
    """True while a PBIDesktop process of any managed prefix exists."""
    return any(prefix.startswith(_profiles(paths)) for prefix in desktop_prefixes(processes))
