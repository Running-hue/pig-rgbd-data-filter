#!/usr/bin/env python3
"""Portable entry point; intentionally parseable by older Python 3 versions."""
import sys


def main():
    if sys.version_info < (3, 9):
        print('Python 3.9 or newer is required. Installed: ' + sys.version.split()[0], file=sys.stderr)
        return 1
    # Windows terminals and redirected logs may otherwise use a legacy code page.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8', errors='replace')
    try:
        from backend.app import main as run
    except ImportError as exc:
        print('Cannot load the application. Use a complete Python installation and keep all project files together.\n' + str(exc), file=sys.stderr)
        return 1
    run()
    return 0


if __name__ == '__main__':
    sys.exit(main())
