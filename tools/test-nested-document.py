#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Test that a document shown from a running page script loads, in an installed prefix.

An offline page calls the host from a timer; the host shows a modal form with a
second browser whose page must run its script within 10 s. Desktop shows
"Feature requires a restart" from the Options OK handler in the same way.
Nothing is sent to Desktop; close Desktop first, as the probe uses its prefix.
"""
import datetime
import json
from pathlib import Path
import subprocess
import sys

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / 'src'))
from pbi_linux.common import Paths, wine_env
from pbi_linux.installation import Installation


def main():
    installed = Installation.load(Paths())
    prefix, runtime = installed.prefix, installed.runtime
    if not prefix.is_dir():
        raise RuntimeError('Installed profile is missing')
    output = root / '.local/nested-document' / datetime.datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    output.mkdir(parents=True, mode=0o700)
    wine = runtime / 'bin/wine'
    env = wine_env(prefix)
    source = root / 'tests/e2e/nested-document-probe.cs'
    executable = output / 'NestedDocumentProbe.exe'
    win = lambda path: 'Z:' + str(path).replace('/', chr(92))
    print('Opening two offline test windows; no action is sent to Desktop.', flush=True)
    result = {'passed': False, 'scope': 'document loaded in a modal dialog shown from a page script',
              'installation_modified': False}
    try:
        commands = [
            ('compile', [r'C:\windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe',
                         '/nologo', '/platform:x64', '/r:System.Windows.Forms.dll',
                         '/r:System.Drawing.dll', '/out:' + win(executable), win(source)], 30),
            ('probe', [win(executable)], 45),
        ]
        for name, args, timeout in commands:
            completed = subprocess.run([str(wine), *args], env=env, capture_output=True,
                                       text=True, timeout=timeout)
            (output / (name + '.log')).write_text(completed.stdout + completed.stderr)
            if name == 'compile' and completed.returncode:
                raise RuntimeError('compile failed; see ' + str(output))
            if name == 'probe':
                line = next((l for l in completed.stdout.splitlines() if l.startswith(('PASS', 'FAIL'))),
                            'FAIL no result')
                result['probe'] = line
                if not line.startswith('PASS'):
                    raise RuntimeError(line + '; see ' + str(output))
        result['passed'] = True
    finally:
        (output / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
    print('PASS: ' + result['probe'][5:] + '. Evidence: ' + str(output))


if __name__ == '__main__':
    main()
