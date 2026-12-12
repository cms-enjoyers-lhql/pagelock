"""Independent macOS LaunchAgent; never modifies another reader installation."""
from __future__ import annotations

import json
import os
from pathlib import Path
import plistlib
import re
import socket
import subprocess
import sys
import time
import urllib.request

LABEL = 'local.document-reader'
PLIST = Path.home()/'Library/LaunchAgents'/f'{LABEL}.plist'
LOG_DIRECTORY = Path.home()/'Library/Logs/DocumentReader'


def run(*arguments, check=True):
    return subprocess.run(arguments, check=check, text=True, capture_output=True)


def domain():
    if sys.platform != 'darwin':
        raise RuntimeError('Login startup is supported on macOS; use serve on other platforms')
    return f'gui/{os.getuid()}'


def definition(catalog, root, pdfjs, port, python=None):
    return {'Label': LABEL, 'ProgramArguments': [str(python or sys.executable), '-m',
            'document_viewer', '--config', str(catalog), '--root', str(root),
            '--pdfjs-dir', str(pdfjs), 'serve', '--port', str(port)],
            'WorkingDirectory': str(Path.home()), 'RunAtLoad': True, 'KeepAlive': True,
            'ThrottleInterval': 5, 'ProcessType': 'Background',
            'StandardOutPath': str(LOG_DIRECTORY/'server.log'),
            'StandardErrorPath': str(LOG_DIRECTORY/'server.err')}


def owned_plist():
    if PLIST.exists() and plistlib.loads(PLIST.read_bytes()).get('Label') != LABEL:
        raise ValueError(f'Refusing to replace another service: {PLIST}')


def healthy(port, expected_pid=None):
    try:
        with urllib.request.urlopen(f'http://127.0.0.1:{port}/health', timeout=2) as response:
            value = json.load(response)
            return value.get('service') == 'document-reader' and (expected_pid is None or value.get('pid') == expected_pid)
    except (OSError, ValueError):
        return False


def job_pid(status):
    match = re.search(r'^\s*pid = (\d+)\s*$', status.stdout, re.MULTILINE)
    return int(match[1]) if match else None


def check_port(port, status):
    with socket.socket() as probe:
        try:
            probe.bind(('127.0.0.1', port))
        except OSError as error:
            pid = job_pid(status)
            if not pid or not healthy(port, pid):
                raise RuntimeError(f'Port {port} is in use; stop the foreground reader or select another port') from error


def install(catalog, root, pdfjs, port):
    user_domain = domain()
    owned_plist()
    check_port(port, run('launchctl', 'print', f'{user_domain}/{LABEL}', check=False))
    value = definition(catalog, root, pdfjs, port)
    # Confirm the exact interpreter can import the installed package before
    # retiring any running instance of our own job.
    run(value['ProgramArguments'][0], '-c', 'import document_viewer.cli')
    LOG_DIRECTORY.mkdir(parents=True, exist_ok=True)
    PLIST.parent.mkdir(parents=True, exist_ok=True)
    temporary = PLIST.with_suffix('.plist.tmp')
    temporary.write_bytes(plistlib.dumps(value)); temporary.chmod(0o600)
    run('launchctl', 'bootout', f'{user_domain}/{LABEL}', check=False)
    temporary.replace(PLIST)
    run('launchctl', 'enable', f'{user_domain}/{LABEL}')
    for attempt in range(6):
        result = run('launchctl', 'bootstrap', user_domain, str(PLIST), check=False)
        if result.returncode != 5:
            break
        time.sleep(.5)
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or 'launchctl bootstrap failed')
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        status = run('launchctl', 'print', f'{user_domain}/{LABEL}', check=False)
        pid = job_pid(status)
        if pid and healthy(port, pid):
            print(f'Login startup installed: {PLIST}\nPresenter: http://127.0.0.1:{port}/')
            return 0
        time.sleep(.25)
    raise RuntimeError(f'LaunchAgent registered but reader is unavailable; check {LOG_DIRECTORY / "server.err"}')


def control(action, port):
    user_domain = domain()
    owned_plist()
    if action == 'status':
        result = run('launchctl', 'print', f'{user_domain}/{LABEL}', check=False)
        print(result.stdout or result.stderr, end='')
        pid = job_pid(result)
        online = bool(pid) and healthy(port, pid)
        print(f'Presenter available: {online}')
        return 0 if not result.returncode and online else 1
    result = run('launchctl', 'bootout', f'{user_domain}/{LABEL}', check=False)
    if result.returncode and run('launchctl', 'print', f'{user_domain}/{LABEL}', check=False).returncode == 0:
        raise RuntimeError(result.stderr.strip() or 'Cannot stop reader')
    if action == 'uninstall' and PLIST.exists():
        PLIST.unlink()
    print('Login startup removed; documents and preferences retained' if action == 'uninstall' else 'Presenter stopped until next login')
    return 0
