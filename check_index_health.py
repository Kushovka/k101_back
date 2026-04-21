#!/usr/bin/env python3
"""
Скрипт для диагностики проблем с большими индексами OpenSearch
"""
import requests
import json
from datetime import datetime

OPENSEARCH_URL = "http://localhost:19200"  # Внешний порт OpenSearch

def get_cluster_health():
    """Проверить здоровье кластера"""
    resp = requests.get(f"{OPENSEARCH_URL}/_cluster/health")
    return resp.json()

def get_indices_stats():
    """Получить статистику по индексам (включая все parsed_files_* индексы)"""
    resp = requests.get(f"{OPENSEARCH_URL}/_cat/indices/parsed_files*,entities?v&h=health,status,index,docs.count,store.size,pri.store.size&format=json")
    return resp.json()

def get_aliases_info():
    """Получить информацию об aliases"""
    resp = requests.get(f"{OPENSEARCH_URL}/_cat/aliases/parsed_files*?v&format=json")
    return resp.json()

def get_ism_status():
    """Проверить статус ISM managed индексов"""
    try:
        resp = requests.get(f"{OPENSEARCH_URL}/_plugins/_ism/explain/parsed_files_*-*")
        return resp.json()
    except Exception:
        return None

def get_circuit_breakers():
    """Проверить circuit breakers"""
    resp = requests.get(f"{OPENSEARCH_URL}/_nodes/stats/breaker")
    data = resp.json()
    node = list(data['nodes'].values())[0]
    return node['breakers']

def get_jvm_stats():
    """Получить статистику JVM"""
    resp = requests.get(f"{OPENSEARCH_URL}/_nodes/stats/jvm")
    data = resp.json()
    node = list(data['nodes'].values())[0]
    return node['jvm']['mem']

def bytes_to_gb(bytes_val):
    """Конвертировать байты в GB"""
    return round(bytes_val / (1024**3), 2)

def main():
    print("=" * 80)
    print("🔍 ДИАГНОСТИКА OPENSEARCH - Анализ больших индексов")
    print("=" * 80)
    print(f"Время проверки: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print()

    try:
        # 1. Здоровье кластера
        print("📊 1. ЗДОРОВЬЕ КЛАСТЕРА")
        print("-" * 80)
        health = get_cluster_health()
        status = health['status']
        status_emoji = "🟢" if status == "green" else "🟡" if status == "yellow" else "🔴"
        print(f"   Статус: {status_emoji} {status.upper()}")
        print(f"   Количество нод: {health['number_of_nodes']}")
        print(f"   Активные шарды: {health['active_shards']}")
        print(f"   Неназначенные шарды: {health['unassigned_shards']}")
        print()

        # 2. Размер индексов
        print("📦 2. РАЗМЕР ИНДЕКСОВ")
        print("-" * 80)
        indices = get_indices_stats()
        total_size = 0
        for idx in indices:
            print(f"   {idx['index']}:")
            print(f"      📄 Документов: {idx['docs.count']:,}")
            print(f"      💾 Размер: {idx['store.size']} (primary: {idx['pri.store.size']})")
            print(f"      ❤️  Здоровье: {idx['health']}")
            print()

        # 2.5. Aliases
        print("   ALIASES:")
        try:
            aliases = get_aliases_info()
            for alias_info in aliases:
                print(f"      {alias_info.get('alias', '?')} -> {alias_info.get('index', '?')} (write: {alias_info.get('is_write_index', '-')})")
            print()
        except Exception as e:
            print(f"      Не удалось получить aliases: {e}")
            print()

        # 2.6. ISM Status
        ism_data = get_ism_status()
        if ism_data:
            managed_indices = {k: v for k, v in ism_data.items() if isinstance(v, dict) and v.get('index.plugins.index_state_management.policy_id')}
            if managed_indices:
                print("   ISM MANAGED INDICES:")
                for idx_name, info in managed_indices.items():
                    state = info.get('state', {}).get('name', '?')
                    print(f"      {idx_name}: state={state}")
                print()

        # 3. Circuit Breakers
        print("⚡ 3. CIRCUIT BREAKERS (критично!)")
        print("-" * 80)
        breakers = get_circuit_breakers()

        parent = breakers['parent']
        request = breakers['request']
        fielddata = breakers['fielddata']

        print(f"   🔴 Parent Breaker:")
        parent_limit = int(parent['limit_size_in_bytes'])
        parent_estimated = int(parent['estimated_size_in_bytes'])
        parent_percent = (parent_estimated / parent_limit) * 100
        parent_emoji = "🔴" if parent_percent > 90 else "🟡" if parent_percent > 75 else "🟢"
        print(f"      {parent_emoji} Использовано: {bytes_to_gb(parent_estimated)} GB / {bytes_to_gb(parent_limit)} GB ({parent_percent:.1f}%)")
        print(f"      Сработал раз: {parent['tripped']}")

        print(f"   🔵 Request Breaker:")
        request_limit = int(request['limit_size_in_bytes'])
        request_estimated = int(request['estimated_size_in_bytes'])
        request_percent = (request_estimated / request_limit) * 100
        request_emoji = "🔴" if request_percent > 90 else "🟡" if request_percent > 75 else "🟢"
        print(f"      {request_emoji} Использовано: {bytes_to_gb(request_estimated)} GB / {bytes_to_gb(request_limit)} GB ({request_percent:.1f}%)")
        print(f"      Сработал раз: {request['tripped']}")

        print(f"   🟣 Field Data Breaker:")
        fielddata_limit = int(fielddata['limit_size_in_bytes'])
        fielddata_estimated = int(fielddata['estimated_size_in_bytes'])
        fielddata_percent = (fielddata_estimated / fielddata_limit) * 100
        fielddata_emoji = "🔴" if fielddata_percent > 90 else "🟡" if fielddata_percent > 75 else "🟢"
        print(f"      {fielddata_emoji} Использовано: {bytes_to_gb(fielddata_estimated)} GB / {bytes_to_gb(fielddata_limit)} GB ({fielddata_percent:.1f}%)")
        print(f"      Сработал раз: {fielddata['tripped']}")
        print()

        # 4. JVM Heap
        print("🧠 4. JVM HEAP MEMORY")
        print("-" * 80)
        jvm = get_jvm_stats()
        heap_used = int(jvm['heap_used_in_bytes'])
        heap_max = int(jvm['heap_max_in_bytes'])
        heap_percent = int(jvm['heap_used_percent'])
        heap_emoji = "🔴" if heap_percent > 85 else "🟡" if heap_percent > 70 else "🟢"
        print(f"   {heap_emoji} Heap использовано: {bytes_to_gb(heap_used)} GB / {bytes_to_gb(heap_max)} GB ({heap_percent}%)")
        print()

        # 5. Рекомендации
        print("💡 5. РЕКОМЕНДАЦИИ")
        print("-" * 80)

        issues = []

        if status != "green":
            issues.append(("🔴 КРИТИЧНО", "Кластер не в статусе green", "Проверьте unassigned shards"))

        if parent['tripped'] > 0:
            issues.append(("🔴 КРИТИЧНО", f"Parent breaker сработал {parent['tripped']} раз",
                          "Увеличьте память или оптимизируйте запросы"))

        if request['tripped'] > 0:
            issues.append(("🔴 КРИТИЧНО", f"Request breaker сработал {request['tripped']} раз",
                          "Запросы требуют слишком много памяти"))

        if heap_percent > 85:
            issues.append(("🔴 КРИТИЧНО", f"Heap заполнен на {heap_percent}%",
                          "Срочно увеличьте heap или очистите кеши"))
        elif heap_percent > 70:
            issues.append(("🟡 ВНИМАНИЕ", f"Heap заполнен на {heap_percent}%",
                          "Рекомендуется увеличить heap память"))

        if parent_percent > 85:
            issues.append(("🟡 ВНИМАНИЕ", "Parent breaker близок к лимиту",
                          "Выполните: docker exec opensearch curl -X POST 'http://localhost:9200/_cache/clear'"))

        if not issues:
            print("   🟢 Все в порядке! Кластер работает нормально.")
        else:
            for severity, problem, solution in issues:
                print(f"   {severity}: {problem}")
                print(f"      → {solution}")
                print()

        print()
        print("🛠️  БЫСТРЫЕ КОМАНДЫ ДЛЯ РЕШЕНИЯ ПРОБЛЕМ:")
        print("-" * 80)
        print("   # Очистить все кеши")
        print("   docker exec opensearch curl -X POST 'http://localhost:9200/_cache/clear'")
        print()
        print("   # Перезапустить OpenSearch с новыми настройками памяти")
        print("   docker-compose restart opensearch")
        print()
        print("   # Форсировать merge сегментов (уменьшает размер, для всех индексов)")
        print("   docker exec opensearch curl -X POST 'http://localhost:9200/parsed_files*/_forcemerge?max_num_segments=5'")
        print()
        print("   # Проверить текущие задачи")
        print("   docker exec opensearch curl -s 'http://localhost:9200/_cat/tasks?v&detailed'")
        print()

    except requests.exceptions.ConnectionError:
        print("❌ ОШИБКА: Не могу подключиться к OpenSearch")
        print("   Проверьте, что OpenSearch запущен:")
        print("   docker-compose ps opensearch")
    except Exception as e:
        print(f"❌ ОШИБКА: {e}")

    print("=" * 80)

if __name__ == "__main__":
    main()
