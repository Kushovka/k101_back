"""
Анализатор обучающих данных - показывает какие колонки встречаются в файлах
"""

import os
import pandas as pd
from collections import Counter
import chardet

def read_file_safe(path):
    """Безопасное чтение файла"""
    ext = os.path.splitext(path)[1].lower()

    try:
        if ext == ".csv":
            # Определяем кодировку
            with open(path, "rb") as f:
                raw = f.read(10000)
                encoding = chardet.detect(raw)["encoding"] or "utf-8"

            try:
                return pd.read_csv(path, encoding=encoding, nrows=0, on_bad_lines="skip")
            except (UnicodeDecodeError, pd.errors.ParserError):
                return pd.read_csv(path, encoding="latin1", nrows=0, on_bad_lines="skip")
        else:
            return pd.read_excel(path, nrows=0)
    except Exception as e:
        print(f"Error reading {os.path.basename(path)}: {str(e)[:100]}")
        return None

def analyze_training_folder(folder="train_data"):
    """Анализирует все файлы в папке и показывает статистику по колонкам"""

    print(f"Analyzing training data in: {folder}\n")

    files = [f for f in os.listdir(folder) if f.endswith((".csv", ".xlsx", ".xls"))]
    print(f"Found {len(files)} files\n")

    all_columns = []
    file_info = []

    for filename in files:
        path = os.path.join(folder, filename)
        df = read_file_safe(path)

        if df is not None:
            cols = list(df.columns)
            all_columns.extend(cols)
            file_info.append({
                "file": filename,
                "columns": cols,
                "num_cols": len(cols)
            })

    # Статистика по колонкам
    print("="*80)
    print("COLUMN FREQUENCY ANALYSIS")
    print("="*80)

    column_counter = Counter(all_columns)

    print(f"\nTotal unique columns: {len(column_counter)}")
    print(f"Total column occurrences: {len(all_columns)}")
    print(f"\nMost common columns:")

    for col, count in column_counter.most_common(30):
        print(f"  {col:40s} -> {count:3d} times")

    # Показываем примеры файлов
    print("\n" + "="*80)
    print("FILE EXAMPLES")
    print("="*80 + "\n")

    for i, info in enumerate(file_info[:5], 1):
        print(f"{i}. {info['file']}")
        print(f"   Columns ({info['num_cols']}): {info['columns'][:5]}...")
        print()

    # Группировка по типам
    print("="*80)
    print("COLUMN TYPE GROUPING")
    print("="*80 + "\n")

    type_groups = {
        "name": [],
        "email": [],
        "phone": [],
        "address": [],
        "age": [],
        "gender": [],
        "date": [],
        "company": [],
        "position": [],
        "other": []
    }

    for col in set(all_columns):
        col_lower = str(col).lower()

        if any(word in col_lower for word in ["имя", "фамилия", "отчество", "name", "фио"]):
            type_groups["name"].append(col)
        elif any(word in col_lower for word in ["email", "почта", "mail", "мейл"]):
            type_groups["email"].append(col)
        elif any(word in col_lower for word in ["телефон", "тел", "phone", "моб"]):
            type_groups["phone"].append(col)
        elif any(word in col_lower for word in ["адрес", "address", "улица", "город", "city"]):
            type_groups["address"].append(col)
        elif any(word in col_lower for word in ["возраст", "age", "лет"]):
            type_groups["age"].append(col)
        elif any(word in col_lower for word in ["пол", "gender", "sex"]):
            type_groups["gender"].append(col)
        elif any(word in col_lower for word in ["дата", "date", "рожден"]):
            type_groups["date"].append(col)
        elif any(word in col_lower for word in ["компания", "company", "организация"]):
            type_groups["company"].append(col)
        elif any(word in col_lower for word in ["должность", "position", "профессия"]):
            type_groups["position"].append(col)
        else:
            type_groups["other"].append(col)

    for group_name, columns in type_groups.items():
        if columns:
            print(f"{group_name.upper()}:")
            for col in sorted(columns)[:10]:
                print(f"  - {col}")
            if len(columns) > 10:
                print(f"  ... and {len(columns) - 10} more")
            print()

if __name__ == "__main__":
    analyze_training_folder()
