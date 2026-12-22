# SPDX-License-Identifier: GPL-3.0-or-later
"""The Wine prefix seam: one managed profile and the runtime that runs it.

Setup, repair and the patches start Windows programs through Prefix, which
owns the runtime's executables, the Windows view of a Linux path, the
maintenance environment, registry edits and the server stop. The session keeps
its own environment (launch.environment) and builds its commands from the same
executables. Recording stands in for Prefix in tests: it records each command
instead of starting Wine.
"""
from dataclasses import dataclass, field
import os
from pathlib import Path
import subprocess
from typing import Callable, Optional

from .common import run

BIN = 'drive_c/Program Files/Microsoft Power BI Desktop/bin'
COMPILER = r'C:\windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe'
KILL_TIMEOUT = 10


def windows_path(path):
    """The path as Windows programs in the prefix see it, through Wine's Z: drive."""
    return 'Z:' + str(path).replace('/', '\\')


def maintenance_env(prefix):
    """The environment for setup, repair and tools; the session builds its own."""
    # Fedora's unixODBC package supplies the versioned runtime library; an
    # unversioned libodbc.so would unnecessarily require development headers.
    env = dict(os.environ, WINEPREFIX=str(prefix), WINEDEBUG='-all',
               WINEDLLOVERRIDES='winemenubuilder.exe=d;msxml3,msxml6,msxml6r=b', LIB_ODBC_DRIVER_MANAGER='libodbc.so.2')
    for key in list(env):
        if key.startswith(('PBI_', 'COMPlus_', 'APPDOMAIN_MANAGER_', 'WEBVIEW2_')):
            env.pop(key, None)
    for key in ('DISPLAY', 'XAUTHORITY', 'WINELOADER', 'WINESERVER', 'WINEDLLPATH', 'WINEARCH'):
        env.pop(key, None)
    return env


@dataclass(frozen=True)
class Prefix:
    prefix: Path
    runtime: Path

    def __post_init__(self):
        object.__setattr__(self, 'prefix', Path(self.prefix))
        object.__setattr__(self, 'runtime', Path(self.runtime))

    @property
    def wine(self):
        return self.runtime / 'bin/wine'

    @property
    def wineserver(self):
        return self.runtime / 'bin/wineserver'

    @property
    def winepath(self):
        return self.runtime / 'bin/winepath'

    @property
    def bin(self):
        return self.prefix / BIN

    def env(self):
        return maintenance_env(self.prefix)

    def command(self, *args):
        """The argument vector that runs a Windows program in this prefix."""
        return [self.wine, *args]

    def reg_add_command(self, key, name, kind, value):
        """reg.exe add of one value; with kind None, reg.exe stores a REG_SZ."""
        return self.command('reg.exe', 'add', key, '/v', name, *(('/t', kind) if kind else ()), '/d', value, '/f')

    def execute(self, argv, **options):
        """Start one program; common.run's options and errors. Recording replaces this."""
        return run(argv, **options)

    def run(self, *args, **options):
        return self.execute(self.command(*args), **options)

    def reg_add(self, env, key, name, kind, value, log):
        self.execute(self.reg_add_command(key, name, kind, value), env=env, log=log)

    def reg_query(self, env, key, name):
        """reg.exe's output for one value of the live registry."""
        return self.run('reg.exe', 'query', key, '/v', name, env=env)

    def kill_server(self, env):
        # A server that ignores -k must not hang maintenance; the -w that
        # follows has its own timeout and reports it.
        try:
            subprocess.run([str(self.wineserver), '-k'], env=env, capture_output=True, timeout=KILL_TIMEOUT)
        except subprocess.TimeoutExpired:
            pass

    def stop_server(self, env, log):
        # Stop only this managed prefix, after idle checks exclude a user session.
        self.kill_server(env)
        self.execute([self.wineserver, '-w'], env=env, timeout=30, log=log)


@dataclass(frozen=True)
class Recording(Prefix):
    """A Prefix that records commands instead of starting Wine.

    Each entry of calls is (argv as strings, options). respond(argv, **options)
    plays the program: it may write its output files, return its standard
    output or raise its failure.
    """
    respond: Optional[Callable] = None
    calls: list = field(default_factory=list, compare=False)

    def execute(self, argv, **options):
        argv = [str(x) for x in argv]
        self.calls.append((argv, options))
        return (self.respond(argv, **options) if self.respond else None) or ''

    def kill_server(self, env):
        self.execute([self.wineserver, '-k'], env=env)

    def commands(self):
        """The argument vectors alone, in order."""
        return [argv for argv, options in self.calls]
