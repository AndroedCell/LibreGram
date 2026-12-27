#!/bin/sh
set -eu
cd "$(dirname "$0")"
venv="$HOME/.local/share/libregram-venv"
bin="$HOME/.local/bin"
python="${PYTHON:-python3}"
"$python" -c 'import sys;sys.exit(0 if sys.version_info >= (3,11) else "Python 3.11+ required")'
"$python" -m venv "$venv"
"$venv/bin/python" -m pip install -r requirements.txt
"$venv/bin/python" -m pip install --no-deps --force-reinstall .
mkdir -p "$bin"
ln -sfn "$venv/bin/libregram" "$bin/libregram"
case ":$PATH:" in
    *":$bin:"*) ;;
    *) echo 'Добавьте в настройки оболочки: export PATH="$HOME/.local/bin:$PATH"' ;;
esac
"$bin/libregram" --version
