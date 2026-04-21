import re 

SQL_KEYWORDS = [
    "SELECT", "INSERT", "UPDATE", "DELETE",
    "CREATE", "DROP", "ALTER", "JOIN", "FROM", "WHERE"
]


def looks_like_sql(text: str) -> bool: 
    """Проверяем, похож ли текст на SQL."""
    return any(kw in text.upper() for kw in SQL_KEYWORDS)


def extract_sql_statement(text: str): 
    """Разбивает текст на SQL-запросы по ';' и возвращает структуру."""
    statements = [stmt.strip() for stmt in text.split(';') if stmt.strip()]
    parsed = []

    for stmt in statements:
        tables = re.findall(r'FROM\s+(\w+)|INTO\s+(\w+)|TABLE\s+(\w+)', stmt, flags=re.I)
        flat_tables = [t for group in tables for t in group if t]
        parsed.append({
            "query": stmt,
            "tables": flat_tables or None,
            "length": len(stmt),
        })

    return parsed   