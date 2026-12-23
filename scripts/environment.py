"""The skill's own Python environment.

server.py and cli.py call ensure() before they import a third-party package. If the
Python that started them is 3.11 or newer and has the packages from requirements.txt,
nothing happens. Otherwise ensure() creates a private virtual environment in the user's
cache folder (once, about half a minute, needs the network) and starts the script again
from there. So `python3` may be Apple's 3.9, or a new Homebrew version without the packages.

Standard library only, and it has to run on Python 3.9. Messages go to stderr: stdout
belongs to the MCP protocol.

CHESS_RESULTS_VENV=0 turns this off: the script then runs with the Python it was given.
"""
import hashlib
import importlib.util
import os
import shutil
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

OLDEST = (3, 11)
NEWEST = 20                       # python3.20 … python3.11 are looked for on the PATH
MODULES = ('mcp.server.fastmcp', 'requests', 'bs4')
REQUIREMENTS = Path(__file__).resolve().parents[1] / 'requirements.txt'
STARTED = 'CHESS_RESULTS_VENV_STARTED'    # set for the second start, so it can't loop


def has_packages():
    if sys.version_info < OLDEST:
        return False
    try:
        return all(importlib.util.find_spec(name) for name in MODULES)
    except ImportError:            # a parent package is missing, or has no fastmcp (mcp 2)
        return False


def cache_folder():
    """The skill's cache folder; the same for every host, so they share one environment."""
    return Path(os.environ.get('XDG_CACHE_HOME') or Path.home() / '.cache') / 'chess-results'


def version_of(python):
    """(major, minor) of an interpreter, None if it doesn't run."""
    try:
        out = subprocess.run([str(python), '-c', 'import sys; print(*sys.version_info[:2])'],
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, timeout=20).stdout.split()
        return int(out[0]), int(out[1])
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None


def find_python():
    """A Python new enough to create the environment with: this one, else one on the PATH
    or in Homebrew's folders (a host may start servers without them on the PATH)."""
    if sys.version_info >= OLDEST:
        return sys.executable
    path = os.pathsep.join([os.environ.get('PATH', ''), '/opt/homebrew/bin', '/usr/local/bin'])
    for name in ['python3'] + ['python3.%d' % minor for minor in range(NEWEST, OLDEST[1] - 1, -1)]:
        python = shutil.which(name, path=path)
        if python and (version_of(python) or (0, 0)) >= OLDEST:
            return python
    raise SystemExit('chess-results needs Python %d.%d or newer; found only %s at %s'
                     % (OLDEST + (sys.version.split()[0], sys.executable)))


def python_in(folder):
    return folder / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')


def is_ready(folder):
    """Finished installing, and its Python still runs (Homebrew may have removed it)."""
    return (folder / 'ready').is_file() and (version_of(python_in(folder)) or (0, 0)) >= OLDEST


@contextmanager
def only_one(lock):
    """Two hosts may start the server at the same moment: the second waits for the first."""
    with open(lock, 'w') as handle:
        try:
            import fcntl
        except ImportError:        # Windows
            yield
            return
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def install(folder):
    python = find_python()
    print('chess-results: installing its Python packages once, in %s' % folder, file=sys.stderr)
    shutil.rmtree(folder, ignore_errors=True)
    for command in ([python, '-m', 'venv', str(folder)],
                    [str(python_in(folder)), '-m', 'pip', 'install', '--quiet',
                     '--disable-pip-version-check', '-r', str(REQUIREMENTS)]):
        done = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=sys.stderr)
        if done.returncode:
            shutil.rmtree(folder, ignore_errors=True)
            raise SystemExit('chess-results: could not install its Python packages (see above). '
                             'Install them yourself with: pip install -r %s' % REQUIREMENTS)
    (folder / 'ready').touch()


def ensure():
    if os.environ.get('CHESS_RESULTS_VENV') == '0' or os.environ.get(STARTED) or has_packages():
        return
    # A changed requirements.txt gets a fresh environment.
    folder = cache_folder() / ('venv-' + hashlib.sha256(REQUIREMENTS.read_bytes()).hexdigest()[:12])
    folder.parent.mkdir(parents=True, exist_ok=True)
    if not is_ready(folder):
        with only_one(folder.with_suffix('.lock')):
            if not is_ready(folder):
                install(folder)
    command = [str(python_in(folder)), os.path.abspath(sys.argv[0])] + sys.argv[1:]
    env = dict(os.environ, **{STARTED: '1'})
    env.pop('PYTHONPATH', None)    # packages of another Python version
    env.pop('PYTHONHOME', None)
    if os.name == 'nt':            # exec would detach from the host's pipes
        raise SystemExit(subprocess.run(command, env=env).returncode)
    os.execve(command[0], command, env)
