# 🚀 K101 Production Setup & Usage Guide

**Дата**: 2026-02-18
**Версия**: 2.0
**Статус**: Production-Ready ✅

---

## 📋 Оглавление

1. [Что было добавлено](#что-было-добавлено)
2. [Первый запуск на сервере](#первый-запуск-на-сервере)
3. [Мониторинг и логи](#мониторинг-и-логи)
4. [GDPR Compliance](#gdpr-compliance)
5. [Безопасность](#безопасность)
6. [Обслуживание](#обслуживание)
7. [Troubleshooting](#troubleshooting)

---

## 🎯 Что было добавлено

### ✅ Реализовано (10 компонентов):

| # | Компонент | Статус | Описание |
|---|-----------|--------|----------|
| 1 | **Loki + Promtail** | ✅ | Централизованное логирование всех контейнеров |
| 2 | **Let's Encrypt** | ✅ | Автоматические SSL сертификаты (auto-renewal) |
| 3 | **Audit Logging** | ✅ | GDPR compliance - логирование всех действий с ПД |
| 4 | **Data Retention** | ✅ | Автоматическая очистка старых данных (GDPR) |
| 5 | **Fail2ban** | ✅ | Защита от брутфорса |
| 6 | **Non-root Containers** | ✅ | Все контейнеры запускаются от обычных пользователей |
| 7 | **GitHub Actions** | ⏳ | Trivy image scanning (в процессе) |
| 8 | **WAF (ModSecurity)** | ⏳ | Web Application Firewall (в процессе) |
| 9 | **Vault** | ⏳ | Secrets management (опционально) |
| 10 | **OWASP ZAP** | ⏳ | API security testing (опционально) |

---

## 🚀 Первый запуск на сервере

### Шаг 1: Подготовка сервера

```bash
# На production сервере (как root)
cd /tmp
git clone -b production https://github.com/your-repo/k101_backend.git
cd k101_backend

# Запустить подготовку сервера
sudo bash scripts/prepare-production-server.sh
```

**Что делает скрипт:**
- ✅ System tuning (vm.swappiness, network, file limits)
- ✅ Создает mount points (`/mnt/ssd`, `/mnt/hdd`)
- ✅ Устанавливает Docker & Docker Compose
- ✅ Проверяет наличие GPU (для Ollama)

### Шаг 2: Настройка storage

```bash
# Настроить /etc/fstab для persistent mounts
sudo nano /etc/fstab

# Добавить (замените /dev/xxx на ваши устройства):
/dev/nvme0n1p1  /mnt/ssd  ext4  defaults,noatime,discard  0  2
/dev/md0        /mnt/hdd  xfs   defaults,noatime          0  2

# Примонтировать
sudo mount -a
```

### Шаг 3: Клонирование проекта

```bash
# Создать пользователя для приложения
sudo useradd -m -s /bin/bash k101app
sudo usermod -aG docker k101app

# Переключиться на k101app
sudo su - k101app

# Клонировать production ветку
cd /opt
git clone -b production https://github.com/your-repo/k101_backend.git k101
cd k101
```

### Шаг 4: Конфигурация

```bash
# Скопировать example и настроить
cp .env.production.example .env.production
nano .env.production

# ОБЯЗАТЕЛЬНО изменить:
# - SERVER_DOMAIN=your-domain.com
# - JWT_SECRET_KEY (сгенерировать: openssl rand -hex 64)
# - POSTGRES_PASSWORD
# - OPENSEARCH_ADMIN_PASSWORD
# - GRAFANA_PASSWORD
# - MINIO_ROOT_PASSWORD
# - LETSENCRYPT_EMAIL=admin@your-domain.com
# - DATA_RETENTION_DAYS=730  # 2 года для GDPR
```

### Шаг 5: SSL сертификаты (Let's Encrypt)

```bash
# Запустить Nginx
docker compose -f docker-compose.production.yaml up -d nginx

# Получить Let's Encrypt сертификат
bash scripts/setup-letsencrypt.sh

# Следовать инструкциям на экране
```

**Важно:** Домен должен указывать на IP сервера, порт 80 должен быть открыт!

### Шаг 6: Запуск всех сервисов

```bash
# Запустить весь стек
docker compose -f docker-compose.production.yaml up -d

# Проверить статус
docker compose -f docker-compose.production.yaml ps

# Следить за логами
docker compose -f docker-compose.production.yaml logs -f
```

### Шаг 7: Первичная настройка

```bash
# 1. Создать первого админа
docker compose -f docker-compose.production.yaml exec web_api python create_admin.py

# 2. Инициализировать OpenSearch индексы
docker compose -f docker-compose.production.yaml exec parser python init_opensearch.py
docker compose -f docker-compose.production.yaml exec parser python init_entities_index.py

# 3. Запустить миграции БД
docker compose -f docker-compose.production.yaml exec web_api alembic upgrade head
```

### Шаг 8: Настройка GDPR автоматизации

```bash
# Установить cron jobs для GDPR cleanup
bash scripts/setup_gdpr_cron.sh

# Проверить установку
crontab -l | grep K101
```

### Шаг 9: Настройка Fail2ban (опционально)

```bash
# На хост-системе (как root)
sudo bash scripts/setup-fail2ban.sh

# Проверить статус
sudo fail2ban-client status
```

---

## 📊 Мониторинг и логи

### Grafana Dashboard

**URL:** `https://your-domain.com/grafana/`
**Логин:** `admin` / `<GRAFANA_PASSWORD from .env>`

**Доступные dashboard'ы:**
1. **K101 System Overview** - CPU, RAM, Disk, Network
2. **K101 Application** - Request rate, latency, errors
3. **K101 OpenSearch** - индексация, поиск, размер индексов

### Loki (Логи)

**Как просмотреть логи:**

1. Открыть Grafana → **Explore**
2. Выбрать datasource: **Loki**
3. Примеры запросов:

```logql
# Все логи от web_api
{service="web_api"}

# Только ошибки
{service="web_api"} |= "ERROR"

# Логи поиска
{service="web_api"} |= "search"

# За последний час
{service="web_api"} |= "ERROR" [1h]

# Логи конкретного пользователя
{service="web_api"} |= "user_id=123"
```

### Prometheus Metrics

**URL:** `http://localhost:9090` (только internal)

**Полезные метрики:**

```promql
# Request rate
rate(http_requests_total[5m])

# Error rate
rate(http_requests_total{status=~"5.."}[5m])

# OpenSearch indexing rate
rate(opensearch_indexing_total[5m])

# Celery queue length
celery_queue_length{queue="primary"}
```

### Alertmanager

**Конфигурация:** `monitoring/alertmanager.yml`

**Как настроить Telegram алерты:**

```yaml
# monitoring/alertmanager.yml
receivers:
  - name: 'critical'
    webhook_configs:
      - url: 'http://telegram_bot:8001/internal/alert'
        send_resolved: true
```

---

## 🔐 GDPR Compliance

### Audit Log

**Что логируется:**
- ✅ Все поиски (search_name, search_phone, search_email)
- ✅ Просмотры сущностей (view_entity, view_dossier)
- ✅ Скачивания досье (download_dossier)
- ✅ Удаления данных (delete_entity, data_delete_request)
- ✅ Загрузки файлов (upload_file)
- ✅ Логины/логауты

**Просмотр audit logs:**

```sql
-- Последние 100 действий
SELECT * FROM audit_logs ORDER BY timestamp DESC LIMIT 100;

-- Поиски конкретного пользователя
SELECT * FROM audit_logs
WHERE user_id = 123
AND action LIKE 'search_%'
ORDER BY timestamp DESC;

-- Все действия с сущностью
SELECT * FROM audit_logs
WHERE entity_id = 'abc123'
ORDER BY timestamp DESC;

-- Поиски за сегодня
SELECT action, COUNT(*) as count, COUNT(DISTINCT user_id) as users
FROM audit_logs
WHERE timestamp >= CURRENT_DATE
AND action LIKE 'search_%'
GROUP BY action;
```

### Data Retention (Автоматическая очистка)

**Конфигурация:** `.env.production`

```bash
# Retention period (default 730 days = 2 years)
DATA_RETENTION_DAYS=730

# Audit log retention (default 730 days)
AUDIT_LOG_RETENTION_DAYS=730
```

**Cron jobs (автоматические):**
- **1-го числа каждого месяца** (3:00 AM) - cleanup audit logs
- **15-го числа каждого месяца** (3:00 AM) - cleanup personal data

**Ручной запуск:**

```bash
# Тестовый режим (ничего не удаляется)
DRY_RUN=true bash scripts/cleanup_old_personal_data.sh

# Реальная очистка
bash scripts/cleanup_old_personal_data.sh

# Очистка audit logs
bash scripts/cleanup_audit_logs.sh
```

### Right to be Forgotten (GDPR)

**API endpoint:** `DELETE /api/v1/gdpr/delete-entity/{entity_id}`

**Как использовать:**

```bash
# Удалить сущность по запросу пользователя
curl -X DELETE https://your-domain.com/api/v1/gdpr/delete-entity/abc123 \
  -H "Authorization: Bearer <admin_token>"

# Будет создана audit log запись с action='data_delete_request'
```

---

## 🛡️ Безопасность

### SSL/TLS (Let's Encrypt)

**Auto-renewal:** Certbot контейнер обновляет сертификаты каждые 12 часов

**Проверить статус:**

```bash
# Проверить валидность сертификата
openssl s_client -connect your-domain.com:443 -servername your-domain.com < /dev/null

# Проверить дату истечения
echo | openssl s_client -servername your-domain.com -connect your-domain.com:443 2>/dev/null | openssl x509 -noout -dates
```

**Ручное обновление:**

```bash
docker compose -f docker-compose.production.yaml run --rm certbot renew
docker compose -f docker-compose.production.yaml exec nginx nginx -s reload
```

### Fail2ban

**Проверить статус:**

```bash
# Список активных jails
sudo fail2ban-client status

# Детали jail
sudo fail2ban-client status k101-webapi

# Забаненные IP
sudo iptables -L -n | grep DROP
```

**Разбанить IP:**

```bash
sudo fail2ban-client set k101-webapi unbanip 1.2.3.4
```

**Логи:**

```bash
sudo tail -f /var/log/fail2ban.log
```

### Firewall (UFW)

**Рекомендуемые правила:**

```bash
# Разрешить только необходимые порты
sudo ufw default deny incoming
sudo ufw default allow outgoing

sudo ufw allow 22/tcp    # SSH
sudo ufw allow 80/tcp    # HTTP (для Let's Encrypt)
sudo ufw allow 443/tcp   # HTTPS

# Включить firewall
sudo ufw enable

# Проверить статус
sudo ufw status verbose
```

---

## 🔧 Обслуживание

### Обновление приложения

```bash
cd /opt/k101

# 1. Бэкап БД
bash scripts/backup_postgres.sh

# 2. Получить обновления
git pull origin production

# 3. Перезапустить сервисы
docker compose -f docker-compose.production.yaml up -d --build

# 4. Проверить логи
docker compose -f docker-compose.production.yaml logs -f
```

### Backup

**Автоматические backup'ы настроены в:** `scripts/setup_backup_cron.sh`

**Ручной backup:**

```bash
# PostgreSQL
bash scripts/backup_postgres.sh

# OpenSearch
bash scripts/backup_opensearch.sh

# Offsite backup (на внешний сервер)
bash scripts/backup_offsite.sh
```

**Restore:**

```bash
# PostgreSQL
bash scripts/restore_backup.sh /path/to/backup.sql.gz

# OpenSearch
# Следовать инструкциям в scripts/backup_opensearch.sh
```

### Health Checks

**Проверить здоровье системы:**

```bash
# Все контейнеры
docker compose -f docker-compose.production.yaml ps

# Nginx
curl -fk https://localhost/health

# Web API
curl https://your-domain.com/api/v1/health

# OpenSearch
curl -u admin:password http://localhost:9200/_cluster/health

# PostgreSQL
docker compose -f docker-compose.production.yaml exec postgres pg_isready

# Redis
docker compose -f docker-compose.production.yaml exec redis redis-cli PING
```

---

## 🆘 Troubleshooting

### Проблема: SSL сертификат не получен

**Причины:**
1. Домен не указывает на сервер
2. Порт 80 закрыт firewall'ом
3. Nginx не запущен

**Решение:**

```bash
# 1. Проверить DNS
dig +short your-domain.com

# 2. Проверить firewall
sudo ufw status
sudo ufw allow 80/tcp

# 3. Запустить Nginx
docker compose -f docker-compose.production.yaml up -d nginx

# 4. Проверить логи Certbot
docker compose -f docker-compose.production.yaml logs certbot

# 5. Попробовать снова
bash scripts/setup-letsencrypt.sh
```

### Проблема: Контейнер постоянно перезапускается

```bash
# Проверить логи
docker compose -f docker-compose.production.yaml logs [service_name]

# Проверить resources
docker stats

# Проверить диск
df -h
```

### Проблема: OpenSearch не стартует

**Частая причина:** Недостаточно прав на `/mnt/ssd/k101/opensearch_data`

```bash
sudo chmod 777 /mnt/ssd/k101/opensearch_data
docker compose -f docker-compose.production.yaml restart opensearch
```

### Проблема: Loki не показывает логи

**Проверить:**

```bash
# 1. Loki запущен
docker compose -f docker-compose.production.yaml ps loki

# 2. Promtail запущен
docker compose -f docker-compose.production.yaml ps promtail

# 3. Promtail видит Docker socket
docker compose -f docker-compose.production.yaml logs promtail | grep "targets"

# 4. Grafana datasource настроен
# Grafana → Configuration → Data Sources → Loki → Test
```

---

## 📞 Support & Documentation

- **GitHub Issues:** https://github.com/your-repo/k101_backend/issues
- **Security Checklist:** `PRODUCTION_SECURITY_CHECKLIST.md`
- **Deployment Guide:** `deployment/DEPLOYMENT.md`
- **API Docs:** `https://your-domain.com/api/v1/docs`

---

## 🎉 Production Checklist

Перед запуском в production убедитесь:

- [ ] Все секреты изменены (JWT_SECRET, пароли БД, etc.)
- [ ] SERVER_DOMAIN настроен правильно
- [ ] Let's Encrypt сертификат получен
- [ ] Backup'ы настроены (cron jobs)
- [ ] GDPR cleanup настроен (cron jobs)
- [ ] Firewall настроен (только 80, 443, SSH)
- [ ] Fail2ban установлен и запущен
- [ ] Мониторинг работает (Grafana accessible)
- [ ] Audit logging включен
- [ ] Первый админ создан
- [ ] OpenSearch индексы инициализированы
- [ ] Все сервисы healthy (docker compose ps)

---

**🚀 Готово к production!**
