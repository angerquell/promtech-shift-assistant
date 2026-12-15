#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

PYTHON_BIN="${PYTHON_BIN:-}"
if [ -z "$PYTHON_BIN" ]; then
  if command -v python3 >/dev/null 2>&1; then PYTHON_BIN=python3
  elif command -v python >/dev/null 2>&1; then PYTHON_BIN=python
  else
    echo "Не найден Python. Установите Python 3.11+ и повторите запуск." >&2
    exit 1
  fi
fi

export PYTHON_BIN
./scripts/prepare_env.sh

if [ ! -d .venv ]; then
  echo "[1/6] Создаю виртуальное окружение…"
  "$PYTHON_BIN" -m venv .venv
fi
if [ -f .venv/bin/activate ]; then
  # shellcheck disable=SC1091
  source .venv/bin/activate
elif [ -f .venv/Scripts/activate ]; then
  # Git Bash on Windows
  # shellcheck disable=SC1091
  source .venv/Scripts/activate
else
  echo "Не найдена активация виртуального окружения .venv." >&2
  exit 1
fi

set -a
# shellcheck disable=SC1091
source .env
set +a

# If no custom CA bundle was provided, use the project-local downloaded certificate.
if [ -z "${GIGACHAT_CA_BUNDLE:-}" ]; then
  GIGACHAT_CA_BUNDLE="./certs/russian_trusted_root_ca_pem.crt"
fi
export GIGACHAT_CA_BUNDLE

VERIFY_VALUE="$(printf '%s' "${GIGACHAT_VERIFY_SSL_CERTS:-true}" | tr '[:upper:]' '[:lower:]')"
if [[ "$VERIFY_VALUE" != "0" && "$VERIFY_VALUE" != "false" && "$VERIFY_VALUE" != "no" && "$VERIFY_VALUE" != "off" ]]; then
  CA_PATH="$GIGACHAT_CA_BUNDLE"
  case "$CA_PATH" in
    /*) ;;
    *) CA_PATH="$ROOT_DIR/$CA_PATH" ;;
  esac
  if [ ! -s "$CA_PATH" ]; then
    DEFAULT_CA="$ROOT_DIR/certs/russian_trusted_root_ca_pem.crt"
    if [ "$CA_PATH" = "$DEFAULT_CA" ] || [ "$CA_PATH" = "$ROOT_DIR/./certs/russian_trusted_root_ca_pem.crt" ]; then
      echo "[2/6] Корневой сертификат не найден — загружаю его…"
      ./scripts/download_gigachat_ca.sh "$DEFAULT_CA"
    else
      echo "Не найден GIGACHAT_CA_BUNDLE: $CA_PATH" >&2
      echo "Проверьте путь в .env или используйте ./scripts/download_gigachat_ca.sh." >&2
      exit 1
    fi
  fi
fi

if [ -z "${GIGACHAT_CREDENTIALS:-}" ]; then
  echo "ВНИМАНИЕ: GIGACHAT_CREDENTIALS пуст. Приложение запустится, но живые запросы к GigaChat работать не будут."
else
  echo "GigaChat Authorization Key найден в .env (значение скрыто)."
fi

mkdir -p .run logs outbox

REQ_HASH="$(python -c 'import hashlib,pathlib;print(hashlib.sha256(pathlib.Path("requirements.txt").read_bytes()).hexdigest())')"
if [ ! -f .run/requirements.sha256 ] || [ "$(cat .run/requirements.sha256)" != "$REQ_HASH" ]; then
  echo "[3/6] Устанавливаю Python-зависимости…"
  python -m pip install -r requirements.txt
  printf '%s' "$REQ_HASH" > .run/requirements.sha256
else
  echo "[3/6] Python-зависимости уже установлены."
fi

port_is_open() {
  python - "$1" <<'PY'
import socket, sys
try:
    with socket.create_connection(("127.0.0.1", int(sys.argv[1])), timeout=0.4):
        raise SystemExit(0)
except OSError:
    raise SystemExit(1)
PY
}

MCP_PORT="${MCP_PORT:-8765}"
APP_HOST="${APP_HOST:-127.0.0.1}"
APP_PORT="${APP_PORT:-8000}"

if port_is_open "$MCP_PORT"; then
  echo "[4/6] MCP уже отвечает на порту $MCP_PORT."
else
  echo "[4/6] Запускаю MCP-сервер учёта…"
  nohup python -m app.mcp_server > logs/mcp.log 2>&1 &
  echo $! > .run/mcp.pid
  for _ in $(seq 1 50); do
    if port_is_open "$MCP_PORT"; then break; fi
    sleep 0.4
  done
  if ! port_is_open "$MCP_PORT"; then
    echo "Не удалось поднять MCP-сервер. Последние строки logs/mcp.log:"
    tail -n 40 logs/mcp.log || true
    exit 1
  fi
fi

if port_is_open "$APP_PORT"; then
  echo "[5/6] FastAPI уже отвечает на порту $APP_PORT."
  echo "Если меняли .env, выполните ./stop.sh && ./start.sh."
else
  echo "[5/6] Запускаю FastAPI и веб-интерфейс…"
  nohup uvicorn app.main:app --host "$APP_HOST" --port "$APP_PORT" > logs/backend.log 2>&1 &
  echo $! > .run/backend.pid
  for _ in $(seq 1 50); do
    if port_is_open "$APP_PORT"; then break; fi
    sleep 0.4
  done
  if ! port_is_open "$APP_PORT"; then
    echo "Не удалось поднять FastAPI. Последние строки logs/backend.log:"
    tail -n 40 logs/backend.log || true
    exit 1
  fi
fi

echo "[6/6] Готово."
echo "Интерфейс: http://127.0.0.1:${APP_PORT}"
echo "API docs:  http://127.0.0.1:${APP_PORT}/docs"
echo "MCP URL:   http://127.0.0.1:${MCP_PORT}/mcp"
echo "Логи:      logs/backend.log и logs/mcp.log (не попадут в Git)"
