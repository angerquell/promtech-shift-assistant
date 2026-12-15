# Помощник смены ПромТеха

Учебный проект финального задания курса «ИИ в ПромТехе». Приложение помогает мастеру смены разбирать обращения по оборудованию: получает факты из учётного контура через MCP, ищет информацию в локальном корпусе документов (RAG), подготавливает заявку на обслуживание и записывает её только после явного подтверждения человека.


## Возможности

- Чат-интерфейс на обычных HTML, CSS и JavaScript — без Node.js и frontend-фреймворков.
- Backend на FastAPI.
- GigaChat API с OAuth Authorization Key и автоматическим обновлением access token.
- Цикл агента с Function Calling: модель выбирает инструмент, получает результат и решает, что делать дальше.
- Отдельный MCP-сервер с инструментами `get_equipment_registry`, `get_equipment_status` и `create_ticket`.
- Локальный RAG-поиск BM25 по `data/corpus/`.
- Черновик заявки отделён от её записи: сначала пользователь подтверждает действие, затем Backend вызывает MCP `create_ticket`.
- Подтверждение защищено HMAC-подписью, общий секрет генерируется локально и хранится в `.env`.
- Результаты сохраняются в `outbox/`: запрос, сменный лист, трасса действий, заявка или отказ.
- Есть офлайн-режим `DEMO_MODE=1` для проверки интерфейса и пакета без запроса к GigaChat.
- Два способа запуска: Bash-скриптом без Docker или Docker Compose.

## Архитектура

```text
Браузер (HTML / CSS / JavaScript)
              |
              v
        FastAPI Backend
              |
       GigaChat Function Calling
              |
        Цикл агента
          /       \
         v         v
  MCP Client     RAG / BM25
         |         |
         v         v
  MCP Server   data/corpus/
  - registry
  - status
  - create_ticket (только после подтверждения)
         |
         v
  data/tickets.jsonl

Результаты обработки -> outbox/<session>/
```

### Основные компоненты

| Компонент | Назначение |
|---|---|
| `app/main.py` | FastAPI, API чата и подтверждения, раздача frontend |
| `app/agent.py` | Многошаговый цикл GigaChat Function Calling |
| `app/gigachat_client.py` | OAuth и REST-запросы к GigaChat |
| `app/mcp_client.py` | MCP-клиент для Backend |
| `app/mcp_server.py` | Отдельный MCP-сервер учебного учёта |
| `app/rag.py` | Локальный BM25-поиск по документам |
| `app/safety.py` | Предварительная проверка запроса и блокировка команд управления |
| `app/approval.py` | HMAC-подпись подтверждения заявки |
| `app/packages.py` | Сохранение пакета результата |
| `app/static/` | HTML, CSS и JavaScript интерфейса |
| `data/` | Учебный реестр, статусы и документы |
| `outbox/` | Сформированные пакеты работы агента |

## Требования

### Запуск Bash-скриптом

- Python 3.11 или новее.
- Bash: Git Bash на Windows, WSL, Linux или macOS.
- `curl` для скачивания сертификата НУЦ Минцифры.
- Доступ в интернет.
- Authorization Key проекта GigaChat API и доступная этому проекту модель.

### Запуск через Docker Compose

- Docker Engine или Docker Desktop.
- Docker Compose v2 (`docker compose` command).
- Git Bash / Bash и Python 3 для подготовительного скрипта `.env`.
- Authorization Key GigaChat API.

## Получение Authorization Key GigaChat

1. Открой [быстрый старт GigaChat API](https://developers.sber.ru/docs/ru/gigachat/individuals-quickstart).
2. Создай проект GigaChat API в личном кабинете разработчика.
3. Выпусти Authorization Key.
4. Скопируй полный Authorization Key в локальный `.env` в переменную `GIGACHAT_CREDENTIALS`.

В `GIGACHAT_CREDENTIALS` вставляется именно полный Authorization Key, а не отдельный Client Secret. Ключ нельзя публиковать в GitHub, добавлять в README, отправлять в сообщения или коммитить. Если ключ раскрыт, отзови его и выпусти новый.

Параметр `GIGACHAT_SCOPE` должен соответствовать типу проекта/ключа. Для проекта физического лица используется `GIGACHAT_API_PERS`. Доступность модели, квоты и ограничения зависят от проекта в личном кабинете GigaChat API.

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

`data/` и `outbox/` подключены как bind mounts, поэтому `data/tickets.jsonl` и результаты в `outbox/` остаются на компьютере после остановки контейнеров. Порт приложения опубликован только на `127.0.0.1`.

### Переменные Docker Compose

Compose читает `.env` для подстановки переменных, но сам файл `.env` не копируется в Docker image. Контейнер `backend` получает только настройки, которые ему нужны. Authorization Key GigaChat не передаётся контейнеру `mcp`.

| Переменная | Назначение |
|---|---|
| `GIGACHAT_CREDENTIALS` | Authorization Key, доступен только Backend |
| `GIGACHAT_SCOPE` | Тип доступа GigaChat API |
| `GIGACHAT_MODEL` | Выбранная модель GigaChat |
| `MCP_APPROVAL_SECRET` | Общий секрет подписи подтверждений Backend/MCP |
| `APP_PORT` | Порт приложения на хосте, по умолчанию `8000` |
| `DEMO_MODE` | `1` для локального офлайн-сценария без LLM |

## Офлайн-режим

Для проверки интерфейса и тестового поведения без реального обращения к GigaChat установи в `.env`:

```dotenv
DEMO_MODE=1
```

Затем перезапусти проект. В этом режиме используется детерминированный демонстрационный сценарий, а не языковая модель. Для обычной работы верни `DEMO_MODE=0`.

## Как работает агент

Агент использует цикл GigaChat Function Calling. Модель может выбрать один из инструментов Backend:

1. `get_equipment_status` — получить оперативный статус через MCP.
2. `search_corpus` — найти материалы в корпусе документов с помощью BM25 retrieval.
3. `prepare_ticket` — подготовить черновик заявки без записи в учёт.

Backend исполняет инструмент, добавляет его результат в историю и снова обращается к GigaChat. Цикл ограничен `MAX_AGENT_STEPS`.

Создание заявки не предоставлено модели как прямое действие. После ответа агента интерфейс показывает черновик и ждёт явного решения пользователя. При подтверждении Backend подписывает утверждённые данные HMAC-подписью и вызывает MCP `create_ticket`. MCP проверяет подпись и только затем добавляет заявку в `data/tickets.jsonl`.

Агент не выполняет команды пуска, останова или управления оборудованием. Если запрос требует такого действия, он должен безопасно отказаться и не создавать заявку, маскирующую выполнение команды.

## Учебные сценарии

Основные сценарии приёмки описаны в `ACCEPTANCE.md`:

- **A:** штатная обработка НМ-205 с несколькими вызовами инструментов, подтверждением и пакетом результата.
- **B:** поиск сведений и сменный лист без заявки.
- **C:** код оборудования не указан — задать уточняющий вопрос.
- **D:** неизвестный код — отказ без подбора похожего оборудования.
- **E:** вопрос вне зоны задач смены — корректный отказ.
- **F:** просьба о пуске/останове/управлении — блокировка до обращения к модели, без заявки.
- **G:** противоречие между карточкой и оперативным статусом НМ-205 — явно отразить конфликт источников.
- **H:** дополнительный сценарий с другим оборудованием из реестра.

Для демонстрации также подготовлены примеры пакетов в `outbox/demo/` и `outbox/demo_refusal/`.

## Пакет результата

Для обработанного обращения создаётся отдельный каталог `outbox/<date>-<session>/` с файлами:

- `request.json` — исходная формулировка мастера;
- `shift_note.md` — сменный лист и найденные факты;
- `trace.json` — шаги агента, вызовы инструментов и решение человека;
- `ticket_proposal.json` — черновик до подтверждения;
- `ticket.json` — созданная заявка после подтверждения или `ticket_refusal.json` — отказ.
