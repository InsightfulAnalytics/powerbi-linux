# SPDX-License-Identifier: GPL-3.0-or-later
"""How launches, sessions and maintenance of one installation keep out of each other's way.

Named coordination, not locks, because a lock alone is not the rule: maintenance
takes its lock and then checks that no Power BI runs. This module owns the lock
names, how long each waiter waits, and the checks made under them; Paths.lock in
common is only the file lock. Both provision and launch use it, so provision no
longer imports launch.

maintenance: whatever changes the installation (setup, repair, update, uninstall,
    connector install, profile) and stop.
launch: held by a session start only (open).
session: held by the broker until it has stopped its Wine server.
"""
import contextlib
import sys
import time
from .common import Error, LockBusy, busy, desktop_open  # LockBusy re-exported: callers catch it here

MAINTENANCE = 'maintenance'
LAUNCH = 'launch'
SESSION = 'session'

# A launch holds its lock while a closing session finishes (SESSION_WAIT), the
# next one starts (START_WAIT) and answers (20 s). A broker can take about 26 s
# to close after its last Desktop: 10 s idle, its theme watcher (up to 8 s) and
# the Wine server stop (up to 7 s).
SESSION_WAIT = 30
START_WAIT = 45
LAUNCH_WAIT = SESSION_WAIT + START_WAIT + 20
# stop first waits this long for the maintenance lock, then LAUNCH_WAIT more
# only if a session start holds it.
STOP_LOCK_WAIT = 5
# Desktop can outlive its last window for a few seconds while it shuts down;
# maintenance takes one still running after this long for an open window.
DESKTOP_EXIT_WAIT = 10

STUCK_HELP = 'If Power BI is stuck, run pbi-linux stop to force it to quit (unsaved changes are lost)'


def wait_for_closing_session(paths):
    """Let a broker that is still shutting Wine down finish first.

    The broker holds the session lock for its whole life. Its last step kills
    the prefix's Wine server, which would also kill Wine processes started for
    a new session or for maintenance in those seconds.
    """
    try:
        with paths.lock(SESSION, wait=SESSION_WAIT):
            pass
    except LockBusy as exc:
        raise Error('Power BI is still closing. Try again in a few seconds. ' + STUCK_HELP) from exc


def starting(paths):
    """True while open holds the launch lock, which only a session start takes."""
    try:
        with paths.lock(LAUNCH):
            return False
    except LockBusy:
        return True


@contextlib.contextmanager
def launching(paths):
    """Hold a session start: launches take turns, and maintenance excludes it at once."""
    with paths.lock(LAUNCH, wait=LAUNCH_WAIT), paths.lock(MAINTENANCE):
        yield


@contextlib.contextmanager
def maintenance(paths):
    """Hold the maintenance lock with no Power BI of this installation running.

    Raises LockBusy if another operation holds the lock, and Error if a Desktop
    or other Wine runs in a managed profile or a session is still closing.
    """
    message = 'Close all managed Power BI windows before maintenance. ' + STUCK_HELP
    with paths.lock(MAINTENANCE):
        _wait_for_session_end(paths, message)
        if busy(paths):
            raise Error(message)
        yield


def _wait_for_session_end(paths, message):
    """Wait for a session whose last window just closed, unless a window is open.

    Its Desktop and Wine's helpers exit within seconds, and its broker stops the
    Wine server last, which would also kill Wine processes maintenance started
    meanwhile. A Desktop still running after DESKTOP_EXIT_WAIT has a window open.
    """
    started = time.monotonic()
    announced = False
    while True:
        try:
            with paths.lock(SESSION):
                return
        except LockBusy:
            pass
        waited = time.monotonic() - started
        if waited >= DESKTOP_EXIT_WAIT and desktop_open(paths):
            raise Error(message)
        if waited >= SESSION_WAIT:
            raise Error('Power BI is still closing. Try again in a few seconds. ' + STUCK_HELP)
        if not announced:
            print('Waiting up to ' + str(SESSION_WAIT) + ' seconds for Power BI to finish closing.',
                  file=sys.stderr, flush=True)
            announced = True
        time.sleep(.2)
