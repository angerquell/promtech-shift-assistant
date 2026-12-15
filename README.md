## Вариант 1. Локальный запуск без Docker

### 1. Клонирование и подготовка

```bash
git clone https://github.com/<YOUR-USERNAME>/<YOUR-REPOSITORY>.git
cd <YOUR-REPOSITORY>
cp .env.example .env
bash scripts/prepare_env.sh
```

Если запускаешь из уже распакованной папки, команды `git clone` и `cd` не нужны.

### 2. Настройка `.env`

Открой `.env` в редакторе и заполни:

```dotenv
GIGACHAT_CREDENTIALS=ВСТАВЬ_ПОЛНЫЙ_AUTHORIZATION_KEY
GIGACHAT_SCOPE=GIGACHAT_API_PERS
GIGACHAT_MODEL=GigaChat-3-Ultra
GIGACHAT_VERIFY_SSL_CERTS=true
GIGACHAT_CA_BUNDLE=./certs/russian_trusted_root_ca_pem.crt
```

`MCP_APPROVAL_SECRET` подготовительный скрипт создаёт автоматически. Не меняй его без необходимости. Не добавляй кавычки вокруг значений и не разбивай Authorization Key на несколько строк.

### 3. Запуск

```bash
./start.sh
```

При первом запуске скрипт:

1. Создаёт `.env` из `.env.example`, если файла ещё нет.
2. Генерирует `MCP_APPROVAL_SECRET`, если он пуст.
3. Создаёт `.venv`.
4. Скачивает корневой сертификат НУЦ Минцифры, если он ещё не найден.
5. Устанавливает Python-зависимости.
6. Запускает MCP-сервер и FastAPI.

Открой приложение: <http://127.0.0.1:8000>

Документация API: <http://127.0.0.1:8000/docs>

Остановка:

```bash
./stop.sh
```

Если менял `.env`, перезапусти оба процесса:

```bash
./stop.sh
./start.sh
```

Логи создаются локально в `logs/backend.log` и `logs/mcp.log`. Они исключены из Git.

### Проверка GigaChat OAuth

Для диагностики авторизации отдельно выполни:

**Windows / Git Bash:**

```bash
./.venv/Scripts/python.exe scripts/check_gigachat.py
```

**Linux / macOS / WSL:**

```bash
.venv/bin/python scripts/check_gigachat.py
```

Скрипт проверяет получение токена и не выводит Authorization Key или сам токен.

## Сертификат НУЦ Минцифры

Для TLS-подключения к GigaChat API может потребоваться корневой сертификат НУЦ Минцифры. В проект добавлен скрипт загрузки сертификата из официального источника:

```bash
bash scripts/download_gigachat_ca.sh
```

По умолчанию сертификат будет сохранён в:

```text
certs/russian_trusted_root_ca_pem.crt
```

`start.sh` запускает этот скрипт автоматически, если сертификат отсутствует и включена проверка TLS. Скрипт сначала пытается скачать файл с обычной проверкой HTTPS; если это не удаётся, использует `curl --insecure` только для первоначальной загрузки сертификата — такой способ приведён в инструкции Сбера. Само приложение продолжает проверять TLS и использует скачанный CA bundle. Файл сертификата исключён из Git и Docker build context; при клонировании репозитория он скачивается заново.

В `.env` путь задаётся так:

```dotenv
GIGACHAT_VERIFY_SSL_CERTS=true
GIGACHAT_CA_BUNDLE=./certs/russian_trusted_root_ca_pem.crt
```

Не отключай TLS-проверку для решения проблем с сертификатами. Дополнительная инструкция: [официальная документация GigaChat о сертификатах](https://developers.sber.ru/docs/ru/gigachat/certificates).

## Вариант 2. Запуск через Docker Compose

Docker Compose поднимает два контейнера:

- `mcp` — отдельный MCP-сервер учёта;
- `backend` — FastAPI, GigaChat-клиент, RAG и frontend.

В Docker Compose Node.js и локальный Python не используются для запуска приложения: Python-зависимости устанавливаются внутри образа. Bash/Python нужны только для подготовительного скрипта на хосте.

### 1. Установи Docker

Установи [Docker Desktop](https://www.docker.com/products/docker-desktop/) на Windows/macOS или Docker Engine и Compose plugin на Linux. Запусти Docker Desktop перед выполнением следующих команд.

### 2. Подготовь `.env` и сертификат

В корне репозитория выполни:

```bash
cp .env.example .env
bash scripts/prepare_env.sh
bash scripts/download_gigachat_ca.sh
```

Открой `.env` и заполни `GIGACHAT_CREDENTIALS`. Подготовительный скрипт создаёт `MCP_APPROVAL_SECRET`; Compose требует, чтобы он был задан.

### 3. Собери и запусти контейнеры

```bash
docker compose up --build -d
```

Проверить состояние:

```bash
docker compose ps
```

Посмотреть логи:

```bash
docker compose logs -f backend
docker compose logs -f mcp
```

Открой <http://127.0.0.1:8000>.

### 4. Остановка и пересборка

Остановить контейнеры, сохранив данные и пакеты на хосте:

```bash
docker compose down
```

Пересобрать после изменения кода или зависимостей:

```bash
docker compose up --build -d
```

### Переменные Docker Compose

| Переменная | Назначение |
|---|---|
| `GIGACHAT_CREDENTIALS` | Authorization Key, доступен только Backend |
| `GIGACHAT_SCOPE` | Тип доступа GigaChat API |
| `GIGACHAT_MODEL` | Выбранная модель GigaChat |
| `MCP_APPROVAL_SECRET` | Общий секрет подписи подтверждений Backend/MCP |
| `APP_PORT` | Порт приложения на хосте, по умолчанию `8000` |
| `DEMO_MODE` | `1` для локального офлайн-сценария без LLM |


- `request.json` — исходная формулировка мастера;
- `shift_note.md` — сменный лист и найденные факты;
- `trace.json` — шаги агента, вызовы инструментов и решение человека;
- `ticket_proposal.json` — черновик до подтверждения;
- `ticket.json` — созданная заявка после подтверждения или `ticket_refusal.json` — отказ.
