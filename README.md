# K101 Backend

K101 is a backend platform for uploading, parsing, indexing, searching, and analyzing large datasets. The project is built as a multi-service Python/FastAPI system with OpenSearch, PostgreSQL, Redis/Celery, MinIO, Ollama, an admin API, and a Telegram bot.

The frontend should integrate mainly with the Web API service under:

```text
/api/v1
```

## What This Project Does

K101 provides:

- user registration, JWT authentication, refresh tokens, password reset, and Telegram 2FA;
- user profiles, balances, free request limits, request history, and statistics;
- paid search flows with configurable pricing;
- search by name, address, VIN, license plate, and advanced field queries;
- cascade search for linked entity discovery;
- AI-generated dossiers through Ollama;
- export of search results and dossiers;
- upload and parsing of CSV, Excel, JSON, TXT, PDF, SQL, and XML files;
- chunked upload for very large files;
- multi-file datasets with column linking and merge flows;
- OpenSearch indexing for fast search;
- manual correction and remapping of parsed fields;
- parsing queue control with pause, resume, cancel, priority, and position management;
- news, comments, reactions, support appeals, and data complaints;
- crypto payment invoices and payment history;
- Telegram bot integration;
- admin tools for users, files, parsing, pricing, statistics, and registrations;
- production-oriented deployment, monitoring, backup, WAF, and security scripts.

## Architecture

```text
Frontend
   |
   v
Web API /api/v1
   |
   +--> Gateway
   |      |
   |      +--> Parser API
   |      +--> OpenSearch
   |
   +--> PostgreSQL
   +--> Redis / Celery
   +--> MinIO
   +--> Ollama
   +--> Telegram Bot
```

Main services:

| Service | Path | Purpose |
| --- | --- | --- |
| Web API | `app/web_api` | Main API for frontend users and admin panels |
| Gateway | `app/gateway` | Upload/search gateway between Web API, parser, and OpenSearch |
| Parser | `app/parser` | File parsing, indexing, reprocessing, datasets, and Celery jobs |
| Admin API | `app/admin` | Separate admin backend |
| Telegram Bot | `app/telegram_bot` | Telegram registration, search, payments, support, and admin actions |
| CORS Proxy | `app/cors_proxy` | Proxy layer for Web API and Admin API |
| Nginx | `nginx` | Production reverse proxy and ModSecurity WAF |
| Monitoring | `monitoring` | Prometheus, Grafana, Loki, Alertmanager configs |

## Tech Stack

- Python 3
- FastAPI
- SQLAlchemy
- PostgreSQL
- OpenSearch
- Redis
- Celery
- MinIO
- Ollama
- Aiogram
- Docker Compose
- Nginx
- ModSecurity
- Prometheus / Grafana / Loki

## Repository Structure

```text
app/
  admin/          Admin API service
  cors_proxy/     CORS proxy services
  gateway/        API Gateway service
  parser/         Parser API, Celery worker, universal parsers
  telegram_bot/   Telegram bot
  web_api/        Main frontend-facing API

deployment/       Deployment and rollback scripts
monitoring/       Prometheus, Grafana, Loki, Alertmanager
nginx/            Reverse proxy and WAF configuration
scripts/          Setup, deploy, backup, cleanup, and security scripts
vault/            Vault config and policies

docker-compose.yaml             Local/development stack
docker-compose.production.yaml  Production stack
docker-compose.vault.yaml       Vault stack
docker-compose.gitea.yaml       Gitea stack
```

## Main API Groups

All routes below are exposed by `app/web_api` with the `/api/v1` prefix unless stated otherwise.

### Authentication

```text
POST /auth/register
POST /auth/login
POST /auth/refresh
POST /auth/logout
POST /auth/request-password-reset
POST /auth/reset-password
POST /auth/setup-password
POST /auth/login-2fa
POST /auth/verify-2fa
```

### Users

```text
GET  /users/profile
PUT  /users/profile
POST /users/balance/deposit
GET  /users/requests
GET  /users/requests/{request_id}
GET  /users/requests/{request_id}/dossier
GET  /users/statistics
POST /users/link-telegram
```

### Search

```text
POST /search/by-name
POST /search/by-address
POST /search/advanced
POST /search/advanced/export
POST /search/dossier
POST /search
```

### Vehicle Search

```text
GET /vehicle/by-vin
GET /vehicle/by-plate
```

### Person / Dossier

```text
GET  /person/{entity_id}/export
POST /person/{entity_id}/reparse-sources
```

### Files

```text
GET    /files
GET    /files/statuses
GET    /files/groups
GET    /files/{file_id}
GET    /files/{file_id}/content
GET    /files/{file_id}/preview
POST   /files/upload
PATCH  /files/{file_id}/description
PATCH  /files/{file_id}/group
DELETE /files/{file_id}
POST   /files/{file_id}/restart
POST   /files/bulk-restart
```

### Chunked Upload

```text
POST   /upload/chunked/init
POST   /upload/chunked/{upload_id}/chunk
POST   /upload/chunked/{upload_id}/complete
DELETE /upload/chunked/{upload_id}
GET    /upload/chunked/{upload_id}
GET    /upload/chunked
```

### Datasets

```text
POST /datasets/upload
GET  /datasets
GET  /datasets/{dataset_id}
GET  /datasets/{dataset_id}/columns
POST /datasets/{dataset_id}/confirm
POST /datasets/{dataset_id}/merge
GET  /datasets/{dataset_id}/entities
POST /datasets/{dataset_id}/add-file
POST /datasets/upload-from-server
```

### Parsing Queue

```text
POST  /parsing-queue/pause-all
POST  /parsing-queue/resume-all
GET   /parsing-queue/global-status
GET   /parsing-queue/current
GET   /parsing-queue
POST  /parsing-queue/{file_id}/pause
POST  /parsing-queue/{file_id}/resume
POST  /parsing-queue/{file_id}/cancel
PATCH /parsing-queue/{file_id}/priority
PATCH /parsing-queue/{file_id}/position
POST  /parsing-queue/{file_id}/move-to-top
```

### Payments

```text
POST /payments/create-invoice
GET  /payments/{payment_id}
GET  /payments/history
POST /payments/webhook
POST /payments/webhook/bithide
POST /payments/webhook/plisio
```

### News

```text
GET    /news
GET    /news/{post_id}
POST   /news
PATCH  /news/{post_id}
DELETE /news/{post_id}
POST   /news/{post_id}/pin
GET    /news/{post_id}/comments
POST   /news/{post_id}/comments
GET    /news/{post_id}/reactions
POST   /news/{post_id}/reactions
DELETE /news/{post_id}/reactions
```

### Appeals And Complaints

```text
POST  /appeals
GET   /appeals/my
GET   /appeals
GET   /appeals/{appeal_id}
PATCH /appeals/{appeal_id}

POST  /complaints
GET   /complaints/my
GET   /complaints
GET   /complaints/{complaint_id}
PATCH /complaints/{complaint_id}
```

### Telegram

```text
POST /telegram/create-link-token
GET  /telegram/link-status/{telegram_id}
POST /telegram/verify-link-token
```

Internal Telegram routes are exposed without the `/api/v1` prefix:

```text
POST /internal/telegram/registration-request
GET  /internal/telegram/registration-status/{telegram_id}
POST /internal/telegram/create-payment-invoice
POST /internal/telegram/appeals
```

## Parser

The parser service supports:

- `.csv`
- `.xls`
- `.xlsx`
- `.json`
- `.txt`
- `.pdf`
- `.sql`
- `.xml`
- `.xlm`

The universal parser validates input files before parsing:

- checks that the file exists;
- rejects empty files;
- validates supported extensions;
- checks magic bytes;
- rejects binary files disguised as text;
- rejects unsupported binary formats such as images, archives, executables, and audio files.

Parser API examples:

```text
POST   /parse
GET    /tasks/{task_id}
POST   /tasks/{task_id}/revoke
GET    /failed-files
POST   /failed-files/{filename}/retry
DELETE /failed-files/{filename}
POST   /files/{raw_file_id}/reprocess
GET    /entities/merged
GET    /entities/{entity_id}/sources
GET    /values/search
```

## Local Development

### 1. Clone The Repository

```bash
git clone <repo-url>
cd k101
```

### 2. Configure Environment

Create a local `.env` file:

```bash
cp .env.example .env
```

Then replace all secrets and provider credentials with your own values.

Important variables:

```text
DB_URL
DB_URL_ASYNC
DATABASE_URL
JWT_SECRET_KEY
INTERNAL_API_KEY
BOT_TOKEN
GATEWAY_URL
PARSER_URL
WEB_API_URL
REDIS_URL
OPENSEARCH_HOST
OPENSEARCH_PORT
OLLAMA_URL
LLM_MODEL
MINIO_ACCESS_KEY
MINIO_SECRET_KEY
CORS_ORIGINS
```

### 3. Start The Stack

```bash
docker compose up -d --build
```

### 4. Check Services

```bash
docker compose ps
```

Common local URLs:

| Service | URL |
| --- | --- |
| Web API | `http://localhost:18003` |
| Web API proxy | `http://localhost:18100` |
| Gateway | `http://localhost:18000` |
| Parser | `http://localhost:18002` |
| Admin API | `http://localhost:18001` |
| Admin API proxy | `http://localhost:18101` |
| OpenSearch | `http://localhost:19200` |
| OpenSearch Dashboards | `http://localhost:15601` |
| PostgreSQL | `localhost:15432` |
| pgAdmin | `http://localhost:15050` |
| MinIO API | `http://localhost:19000` |
| MinIO Console | `http://localhost:19001` |
| Ollama | `http://localhost:11435` |

### 5. API Documentation

When `DEBUG=True`, FastAPI documentation is available at:

```text
http://localhost:18003/docs
http://localhost:18000/docs
http://localhost:18002/docs
http://localhost:18001/docs
```

## Database And Migrations

The Web API service initializes and migrates PostgreSQL through dedicated compose services:

```text
webapi_db_init
webapi_migrations
```

Migration files are stored in:

```text
app/web_api/migrations
```

## OpenSearch

OpenSearch indexes are initialized by:

```text
opensearch_init
entities_index_init
```

Useful scripts:

```text
app/parser/init_opensearch.py
app/parser/init_entities_index.py
app/parser/reindex_entities.py
app/parser/reindex_all.py
check_index_health.py
```

## Testing

The repository contains tests for Web API, Admin API, and Parser modules:

```bash
pytest
```

Targeted examples:

```bash
pytest app/web_api/tests
pytest app/admin/tests
pytest app/parser/tests
```

## Production

Production-related files:

```text
docker-compose.production.yaml
PRODUCTION_SETUP_GUIDE.md
SECURITY_FEATURES_GUIDE.md
deployment/
scripts/
nginx/
monitoring/
vault/
```

Production stack includes:

- Nginx reverse proxy;
- ModSecurity WAF;
- Let's Encrypt setup scripts;
- Prometheus;
- Grafana dashboards;
- Loki and Promtail;
- Alertmanager;
- backup and restore scripts;
- Vault support;
- GDPR cleanup scripts;
- fail2ban setup.

See:

```text
PRODUCTION_SETUP_GUIDE.md
SECURITY_FEATURES_GUIDE.md
```

## Security Notice

Do not commit real secrets.

Before publishing this repository, check `.env.example` and `.env.production.example` carefully. If they contain real tokens, API keys, SMTP passwords, JWT secrets, payment provider credentials, or Telegram bot tokens, rotate those credentials immediately and replace them with placeholders.

Recommended placeholder format:

```text
BOT_TOKEN=replace_me
JWT_SECRET_KEY=replace_me
INTERNAL_API_KEY=replace_me
CRYPTOCLOUD_API_KEY=replace_me
PLISIO_API_KEY=replace_me
SMTP_PASSWORD=replace_me
```

## License

Add your project license here.

