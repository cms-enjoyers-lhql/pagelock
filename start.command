#!/bin/sh
set -eu
project_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
for python in python3 /opt/homebrew/bin/python3 /usr/local/bin/python3; do
  if "$python" -c 'import sys; raise SystemExit(sys.version_info < (3, 10))' >/dev/null 2>&1; then
    exec "$python" "$project_dir/start.py" "$@"
  fi
done
printf '%s\n' 'Presenter requires Python 3.10 or later. Install Python and run start.command again.' >&2
exit 1
