# DocVault

API для загрузки PDF в MinIO. После загрузки worker извлекает текст документа.

## Запуск

```bash
docker compose build
docker compose up -d minio minio-cold worker api
docker compose run --rm helper reset
docker compose run --rm --entrypoint python3 helper setup_s3.py
docker compose exec worker mc alias set local http://minio:9000 minioadmin minioadmin
```

`setup_s3.py` настраивает COLD, события, policy и lifecycle. Загружает три версии `contract.pdf`, публичный пример и PDF на 50 MiB частями по 5 MiB. Для документов используется PDF из условия задания.

API доступен на `localhost:8000`, S3 на `localhost:9000`, консоль на `localhost:9001`. Логин и пароль MinIO: `minioadmin` / `minioadmin`. Если порт консоли занят, задайте `MINIO_CONSOLE_PORT=19001` в `.env`. Нужен Compose 2.24.4 или новее.

Отдельный `minio-cold` нужен для COLD. В комплектном helper пропущен аргумент `local` при регистрации уровня, а перезапуск без JSON-режима падает на отсутствии TTY. Это учтено в `setup_s3.py`.

## API

Все запросы требуют `X-API-Key` по шаблону `[A-Za-z0-9_-]+`.

| Метод | Путь | Результат |
|---|---|---|
| POST | `/api/v1/documents` | Загрузка PDF, multipart-поле `file` |
| GET | `/api/v1/documents` | Документы владельца |
| GET | `/api/v1/documents/{doc_id}/url` | Ссылка на скачивание на 3600 секунд |
| POST | `/api/v1/analytics/rebuild` | CSV с колонками `owner,type,size_bytes` |

```bash
curl -H 'X-API-Key: user-12345' -F 'file=@docs/task.pdf;type=application/pdf' \
  http://localhost:8000/api/v1/documents
curl -H 'X-API-Key: user-12345' http://localhost:8000/api/v1/documents
curl -H 'X-API-Key: user-12345' http://localhost:8000/api/v1/documents/contract/url
curl -X POST -H 'X-API-Key: user-12345' http://localhost:8000/api/v1/analytics/rebuild
```

## Проверки

```bash
docker compose run --rm helper check infrastructure api structure
docker compose exec worker mc rm local/docvault/docs/user-12345/originals/contract.pdf
docker compose run --rm helper check versioning multipart access events
docker compose exec worker mc ilm export local/docvault
docker compose exec worker mc ilm tier ls local
docker compose exec worker mc event list local/docvault
docker compose run --rm --entrypoint sh helper -c 'mc alias set local http://minio:9000 minioadmin minioadmin && python3 helper.py erasure'
docker compose run --rm helper check resilience
docker compose run --rm --entrypoint python3 helper s3_select.py
docker compose run --rm helper check all
```

Скриншоты вывода команд находятся в [screenshots/](screenshots/).
