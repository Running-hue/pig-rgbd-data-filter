#!/bin/sh
# macOS / Linux. Run relative to this script, even from a different working directory.
cd -- "$(dirname -- "$0")/.." || exit 1
for candidate in python3 python; do
    if command -v "$candidate" >/dev/null 2>&1 &&
        "$candidate" -c 'import sys; sys.exit(sys.version_info < (3, 9))' 2>/dev/null; then
        exec "$candidate" -X utf8 -B -u start.py "$@"
    fi
done
printf '%s\n' 'Python 3.9 or newer was not found. Install Python, then run this launcher again.' >&2
exit 1
