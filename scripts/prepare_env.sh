#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

if [ ! -f .env ]; then
  cp .env.example .env
  echo "Создан .env из .env.example. Впишите Authorization Key в GIGACHAT_CREDENTIALS."
fi

PYTHON_BIN="${PYTHON_BIN:-}"
if [ -z "$PYTHON_BIN" ]; then
  if command -v python3 >/dev/null 2>&1; then
    PYTHON_BIN=python3
  elif command -v python >/dev/null 2>&1; then
    PYTHON_BIN=python
  else
    echo "Не найден Python. Установите Python 3.11+ и повторите запуск." >&2
    exit 1
  fi
fi

SECRET_CANDIDATE="$("$PYTHON_BIN" -c 'import secrets; print(secrets.token_urlsafe(48))')"
STATUS="$("$PYTHON_BIN" - "$SECRET_CANDIDATE" <<'PY'
from pathlib import Path
import sys

path = Path('.env')
secret_candidate = sys.argv[1]
lines = path.read_text(encoding='utf-8').splitlines()
indices = [i for i, line in enumerate(lines) if line.strip().startswith('MCP_APPROVAL_SECRET=')]
existing = ''
for i in indices:
    value = lines[i].split('=', 1)[1].strip()
    if value:
        existing = value
        break
secret = existing or secret_candidate
replacement = f'MCP_APPROVAL_SECRET={secret}'
if indices:
    first = indices[0]
    lines = [line for i, line in enumerate(lines) if i not in indices]
    lines.insert(first, replacement)
else:
    lines.append(replacement)
path.write_text('\n'.join(lines) + '\n', encoding='utf-8')
print('existing' if existing else 'generated')
PY
)"

if [ "$STATUS" = "generated" ]; then
  echo "Сгенерирован локальный MCP_APPROVAL_SECRET и сохранён в .env."
else
  echo "MCP_APPROVAL_SECRET уже настроен; значение сохранено."
fi
