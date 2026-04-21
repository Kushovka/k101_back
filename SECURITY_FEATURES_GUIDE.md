# 🛡️ K101 Complete Security Features Guide

**Дата**: 2026-02-18
**Версия**: 3.0 - Complete Security Stack
**Статус**: 100% Production-Ready ✅

---

## 🎯 Что реализовано (10/10 компонентов)

| # | Компонент | Статус | Критичность | Описание |
|---|-----------|--------|-------------|----------|
| 1 | **Loki + Promtail** | ✅ | 🔴 HIGH | Централизованное логирование |
| 2 | **Let's Encrypt** | ✅ | 🔴 HIGH | SSL/TLS автоматизация |
| 3 | **Audit Logging** | ✅ | 🔴 HIGH | GDPR compliance (Article 30) |
| 4 | **Data Retention** | ✅ | 🔴 HIGH | GDPR compliance (Article 17) |
| 5 | **Fail2ban** | ✅ | 🟡 MED | Защита от брутфорса |
| 6 | **Non-root Containers** | ✅ | 🟡 MED | Privilege escalation prevention |
| 7 | **WAF (ModSecurity)** | ✅ | 🔴 HIGH | OWASP Top 10 protection |
| 8 | **Trivy** | ✅ | 🟡 MED | Vulnerability scanning (CI/CD) |
| 9 | **Vault** | ✅ | 🟢 LOW | Secrets management (optional) |
| 10 | **OWASP ZAP** | ✅ | 🟢 LOW | API security testing (CI/CD) |

---

## 📖 Компонент 7: WAF (ModSecurity + OWASP CRS)

### Что это?
**Web Application Firewall** - защита от OWASP Top 10 атак на уровне HTTP.

### Возможности:
- ✅ **SQL Injection** protection
- ✅ **XSS** (Cross-Site Scripting) blocking
- ✅ **Path Traversal** prevention
- ✅ **SSRF** (Server-Side Request Forgery) blocking
- ✅ **Malicious File Upload** blocking
- ✅ **Command Injection** detection
- ✅ **Rate Limiting** (дополнительный слой)
- ✅ **Data Leakage Prevention**

### Установка:

```bash
# Собрать Nginx с ModSecurity
docker compose -f docker-compose.production.yaml build nginx

# Запустить
docker compose -f docker-compose.production.yaml up -d nginx
```

### Конфигурация:

**Paranoia Level** (строгость правил):
- Level 1: Basic (production, **текущий**) ✅
- Level 2: Elevated
- Level 3: High (возможны false positives)
- Level 4: Maximum (много false positives)

Изменить в `nginx/modsecurity/main.conf`:
```
setvar:tx.paranoia_level=2
```

### Просмотр логов:

```bash
# Все заблокированные запросы
docker exec nginx tail -f /var/log/nginx/modsec_audit.log

# Логи Nginx (включают ModSecurity)
docker compose -f docker-compose.production.yaml logs -f nginx | grep ModSecurity

# Через Loki (Grafana → Explore)
{service="nginx"} |= "ModSecurity"
```

### Кастомные правила (K101):

**Файл:** `nginx/modsecurity/k101-custom-rules.conf`

**Примеры:**
- SQL injection в search query → Block
- XSS в пользовательском вводе → Block
- Файлы .exe, .sh, .php → Block
- Internal IP в параметрах → Block (SSRF)
- Файлы > 100MB → Block

**Добавить свое правило:**
```
SecRule ARGS:my_param "@rx malicious_pattern" \
    "id:1700,\
     phase:2,\
     block,\
     log,\
     msg:'Custom rule triggered'"
```

### Whitelist endpoint (если false positive):

```
SecRule REQUEST_URI "@streq /api/v1/my-endpoint" \
    "id:1999,\
     phase:1,\
     pass,\
     nolog,\
     ctl:ruleEngine=Off"
```

### Метрики:

```promql
# Blocked requests count
sum(rate(nginx_http_requests_total{status="403"}[5m]))

# ModSecurity rule triggers (custom metric)
modsecurity_blocked_requests_total
```

---

## 📖 Компонент 8: Trivy (Container Vulnerability Scanning)

### Что это?
Автоматическое сканирование Docker образов на уязвимости в CI/CD.

### Когда запускается:
- ✅ При каждом `git push` (любая ветка)
- ✅ При Pull Request
- ✅ Ежедневно в 2:00 AM UTC (cron)
- ✅ Вручную (GitHub Actions → Run workflow)

### Что сканирует:
1. **Docker Images** (все 6 сервисов + Nginx)
2. **Python Dependencies** (requirements.txt)
3. **Secrets** в коде (блокирует commit)

### Результаты:

**GitHub Security Tab:**
```
Repository → Security → Code scanning alerts
```

**Фильтры:**
- By tool: Trivy
- By severity: CRITICAL, HIGH, MEDIUM, LOW
- By category: trivy-web_api, trivy-parser, etc.

### Локальный запуск (на dev машине):

```bash
# Сканировать образ
docker run --rm -v /var/run/docker.sock:/var/run/docker.sock \
  aquasec/trivy:latest image k101/web_api:latest

# Сканировать файловую систему
docker run --rm -v $(pwd):/app \
  aquasec/trivy:latest fs /app/app/web_api

# Сканировать зависимости
trivy fs --scanners vuln app/web_api/requirements.txt
```

### Настройка:

**Файл:** `.github/workflows/security-scan.yml`

**Изменить severity threshold:**
```yaml
severity: 'CRITICAL,HIGH'  # Только критичные и высокие
# или
severity: 'CRITICAL,HIGH,MEDIUM'  # + средние
```

**Fail build при CRITICAL:**
```yaml
exit-code: '1'  # Fail (current)
# или
exit-code: '0'  # Don't fail, just report
```

### Исправление уязвимостей:

1. **Python зависимости:**
```bash
# Обновить пакет
pip install --upgrade package-name

# Проверить
trivy fs app/web_api/requirements.txt
```

2. **Base image уязвимости:**
```dockerfile
# Обновить base image
FROM python:3.11-slim  # Вместо старой версии
```

3. **System packages (Alpine):**
```dockerfile
RUN apk upgrade --no-cache
```

---

## 📖 Компонент 9: Vault (Secrets Management) - Optional

### Что это?
Централизованное хранилище секретов (alternative to .env files).

### Когда использовать:
- ✅ Если нужна ротация секретов
- ✅ Если нужен audit trail доступа к секретам
- ✅ Если несколько сред (dev, staging, prod)
- ❌ Для простого деплоя `.env` достаточно

### Установка:

```bash
# 1. Запустить Vault
docker compose -f docker-compose.production.yaml -f docker-compose.vault.yaml up -d vault

# 2. Инициализировать
bash scripts/setup-vault.sh

# Сохранить ключи!
# vault-keys.json - 5 unseal keys + root token
# vault-app-token.txt - токен для приложений
```

### Использование:

**Сохранить секрет:**
```bash
# Установить VAULT_TOKEN
export VAULT_TOKEN=$(cat vault-app-token.txt)

# Сохранить
vault kv put secret/k101/database password="MySecurePassword123"
vault kv put secret/k101/jwt key="$JWT_SECRET_KEY"

# Прочитать
vault kv get secret/k101/database
vault kv get -field=password secret/k101/database
```

**В приложении (Python):**
```python
import hvac

client = hvac.Client(
    url='http://vault:8200',
    token=os.getenv('VAULT_TOKEN')
)

# Читать секрет
secret = client.secrets.kv.v2.read_secret_version(
    path='k101/database'
)
password = secret['data']['data']['password']
```

**В docker-compose:**
```yaml
web_api:
  environment:
    - VAULT_ADDR=http://vault:8200
    - VAULT_TOKEN=${VAULT_APP_TOKEN}
```

### Unseal Vault (после рестарта):

```bash
# Vault запечатывается после каждого рестарта!
# Unseal тремя ключами:

UNSEAL_KEY_1="..."  # Из vault-keys.json
UNSEAL_KEY_2="..."
UNSEAL_KEY_3="..."

vault operator unseal $UNSEAL_KEY_1
vault operator unseal $UNSEAL_KEY_2
vault operator unseal $UNSEAL_KEY_3

# Проверить статус
vault status
```

**Auto-unseal (production):**
- AWS KMS
- Google Cloud KMS
- Azure Key Vault

### Ротация секретов:

```bash
# Обновить секрет (создается новая версия)
vault kv put secret/k101/database password="NewPassword456"

# Откатить на предыдущую версию
vault kv rollback -version=1 secret/k101/database

# История версий
vault kv metadata get secret/k101/database
```

---

## 📖 Компонент 10: OWASP ZAP (API Security Testing)

### Что это?
Автоматическое тестирование API на уязвимости (penetration testing).

### Когда запускается:
- ✅ **Baseline Scan**: Еженедельно (Sunday 3 AM)
- ✅ **API Scan**: Еженедельно
- ✅ **Full Scan**: Еженедельно (только scheduled)
- ✅ Вручную: GitHub Actions → API Security Testing

### Типы сканов:

**1. Baseline Scan (быстрый):**
- Passive scanning
- ~5-10 минут
- Не влияет на данные

**2. API Scan:**
- Использует OpenAPI/Swagger spec
- Тестирует все endpoints
- ~15-30 минут

**3. Full Scan (deep):**
- Active scanning
- Spider + all attacks
- ~1-2 часа
- **Только на test/staging окружении!**

### Результаты:

**GitHub Security Tab:**
```
Repository → Security → Code scanning alerts
Filter by: zaproxy
```

**Auto-created Issues:**
При обнаружении уязвимостей → автоматически создается Issue с меткой `security`.

### Локальный запуск:

**Docker:**
```bash
# Baseline scan
docker run -v $(pwd):/zap/wrk/:rw \
  owasp/zap2docker-stable zap-baseline.py \
  -t https://your-domain.com \
  -r baseline-report.html

# API scan
docker run -v $(pwd):/zap/wrk/:rw \
  owasp/zap2docker-stable zap-api-scan.py \
  -t https://your-domain.com/api/v1/openapi.json \
  -f openapi \
  -r api-report.html
```

**GUI (для глубокого анализа):**
```bash
docker run -p 8080:8080 -p 8090:8090 \
  owasp/zap2docker-stable zap-webswing.py

# Открыть: http://localhost:8080/zap
```

### Настройка правил:

**Файл:** `.zap/rules.tsv`

**Формат:**
```tsv
RULE_ID	THRESHOLD	ACTION
10202	FAIL	# SQL Injection - блокировать
10023	WARN	# Debug messages - предупреждать
10027	IGNORE	# Cookie flags - игнорировать
```

**Примеры:**
- `FAIL` - падать CI/CD
- `WARN` - показывать, но не падать
- `IGNORE` - полностью игнорировать
- `INFO` - информационно

### Whitelist endpoints:

```tsv
# В .zap/rules.tsv
10000	IGNORE	/health
10000	IGNORE	/metrics
```

### Интеграция с разработкой:

**Pre-commit hook (локально):**
```bash
# .git/hooks/pre-push
docker run --rm owasp/zap2docker-stable zap-baseline.py \
  -t http://localhost:8000 \
  -l FAIL || exit 1
```

---

## 🔒 Общие Security Best Practices

### 1. Регулярные обновления

```bash
# Еженедельно (cron)
docker compose -f docker-compose.production.yaml pull
docker compose -f docker-compose.production.yaml up -d --build

# Проверить обновления
docker images --filter "dangling=true"
docker system prune -a
```

### 2. Мониторинг security metrics

**Grafana Dashboard** - добавить панели:
```promql
# WAF blocks
sum(rate(nginx_http_requests_total{status="403"}[5m]))

# Failed logins
sum(rate(audit_logs_total{action="login",success="false"}[5m]))

# Trivy vulnerabilities (custom exporter)
trivy_vulnerabilities_total{severity="CRITICAL"}
```

### 3. Incident Response Plan

**При обнаружении атаки:**

1. **Проверить WAF logs:**
```bash
docker exec nginx tail -100 /var/log/nginx/modsec_audit.log
```

2. **Проверить Fail2ban:**
```bash
sudo fail2ban-client status k101-webapi
```

3. **Проверить Audit logs:**
```sql
SELECT * FROM audit_logs
WHERE timestamp > NOW() - INTERVAL '1 hour'
AND (success = false OR action LIKE '%delete%')
ORDER BY timestamp DESC;
```

4. **Забанить IP (если нужно):**
```bash
# Через Fail2ban
sudo fail2ban-client set k101-webapi banip 1.2.3.4

# Через iptables (прямо)
sudo iptables -A INPUT -s 1.2.3.4 -j DROP
```

5. **Проверить compromised credentials:**
```bash
# Сбросить пароли пользователей
# Отозвать JWT токены
# Ротировать API keys
```

### 4. Security Checklist (ежемесячно)

```
[ ] Проверить GitHub Security alerts (Trivy)
[ ] Проверить OWASP ZAP results
[ ] Review ModSecurity audit logs
[ ] Проверить Fail2ban статистику
[ ] Обновить base Docker images
[ ] Обновить Python dependencies
[ ] Review audit logs на аномалии
[ ] Тест backup restore process
[ ] Проверить SSL expiration (Let's Encrypt auto-renews)
[ ] Review Grafana security dashboards
```

---

## 📊 Security Metrics Dashboard

**Создать в Grafana:**

```json
{
  "panels": [
    {
      "title": "WAF Blocked Requests",
      "query": "sum(rate(nginx_http_requests_total{status=\"403\"}[5m]))"
    },
    {
      "title": "Failed Logins (24h)",
      "query": "sum(increase(audit_logs_total{action=\"login\",success=\"false\"}[24h]))"
    },
    {
      "title": "Trivy Critical Vulnerabilities",
      "query": "trivy_vulnerabilities_total{severity=\"CRITICAL\"}"
    },
    {
      "title": "Fail2ban Banned IPs",
      "query": "fail2ban_banned_ips_total"
    }
  ]
}
```

---

## 🎓 Обучение команды

### Для разработчиков:

1. **Не коммитить секреты** → Trivy заблокирует
2. **Обновлять dependencies** при Trivy alerts
3. **Тестировать с ModSecurity локально** (docker-compose.dev.yaml)
4. **Понимать OWASP Top 10**

### Для DevOps:

1. **Мониторить WAF logs** ежедневно
2. **Review Trivy results** еженедельно
3. **Update & patch** систематически
4. **Incident response drill** ежеквартально

### Для Security Team:

1. **Настроить Alertmanager** → Telegram alerts
2. **Tune ModSecurity rules** (reduce false positives)
3. **Pen testing** с OWASP ZAP ежемесячно
4. **Security audit** ежеквартально

---

## 📞 Support

- **GitHub Issues:** [Security]
- **Security Contact:** security@your-domain.com
- **CVE Reporting:** Через GitHub Security Advisories

---

**🛡️ K101 - Production-Ready Security Stack ✅**
