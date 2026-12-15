#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DEFAULT_OUTPUT="$ROOT_DIR/certs/russian_trusted_root_ca_pem.crt"
OUTPUT_PATH="${1:-$DEFAULT_OUTPUT}"
case "$OUTPUT_PATH" in
  /*) ;;
  *) OUTPUT_PATH="$ROOT_DIR/$OUTPUT_PATH" ;;
esac

CERT_URL="https://gu-st.ru/content/lending/russian_trusted_root_ca_pem.crt"

if ! command -v curl >/dev/null 2>&1; then
  echo "Не найдена команда curl. Установите curl и повторите скачивание сертификата." >&2
  exit 1
fi

mkdir -p "$(dirname "$OUTPUT_PATH")"
TMP_PATH="${OUTPUT_PATH}.download.$$"
trap 'rm -f "$TMP_PATH"' EXIT

echo "Скачиваю корневой сертификат НУЦ Минцифры с официального адреса…"
if ! curl --fail --location --silent --show-error \
  --retry 2 --connect-timeout 15 --max-time 120 \
  "$CERT_URL" --output "$TMP_PATH"; then
  echo "Обычная проверка TLS при загрузке сертификата не прошла." >&2
  echo "В инструкции Сбера для первоначального скачивания этого сертификата приведён curl -k." >&2
  echo "Повторяю только загрузку сертификата с -k; проверка TLS в самом приложении останется включённой." >&2
  curl --insecure --fail --location --silent --show-error \
    --retry 2 --connect-timeout 15 --max-time 120 \
    "$CERT_URL" --output "$TMP_PATH"
fi

if ! grep -q -- '-----BEGIN CERTIFICATE-----' "$TMP_PATH"; then
  echo "Скачанный файл не похож на PEM-сертификат. Исходный файл не изменён." >&2
  exit 1
fi

mv "$TMP_PATH" "$OUTPUT_PATH"
trap - EXIT

echo "Сертификат сохранён: ${OUTPUT_PATH#$ROOT_DIR/}"
echo "TLS-проверка останется включённой. Файл сертификата исключён из Git."
