"""
Скрипт для детальной оценки обученной модели
"""

import os
import pandas as pd
import numpy as np
import joblib
from sklearn.metrics import classification_report, confusion_matrix
from sklearn.model_selection import train_test_split
from feature_engineering import column_features, normalize_label
import chardet
from collections import Counter


def read_file_with_detect(path):
    ext = os.path.splitext(path)[1].lower()
    if ext == ".csv":
        with open(path, "rb") as f:
            raw = f.read(10000)
            encoding = chardet.detect(raw)["encoding"] or "utf-8"
        try:
            return pd.read_csv(path, encoding=encoding, engine="python", on_bad_lines="skip")
        except Exception:
            return pd.read_csv(path, encoding="latin1", engine="python", on_bad_lines="skip")
    else:
        return pd.read_excel(path)


def evaluate_model(data_folder="train_data", model_path="models/column_classifier.pkl"):
    """Оценивает модель на тестовых данных"""

    print("=" * 60)
    print("ОЦЕНКА ML-МОДЕЛИ ДЛЯ ДЕТЕКЦИИ КОЛОНОК")
    print("=" * 60)
    print()

    # Загружаем модель
    if not os.path.exists(model_path):
        print(f"❌ Модель не найдена: {model_path}")
        return

    model = joblib.load(model_path)
    print(f"[OK] Модель загружена: {model_path}")
    print(f"     Размер: {os.path.getsize(model_path) / (1024*1024):.2f} МБ")
    print()

    # Загружаем данные
    X, y = [], []

    files = [f for f in os.listdir(data_folder) if f.endswith((".csv", ".xlsx", ".xls"))]
    print(f"[*] Загрузка данных из {len(files)} файлов...")

    for file in files:
        path = os.path.join(data_folder, file)
        try:
            df = read_file_with_detect(path)
            headers = df.columns
            df.columns = list(range(len(headers)))

            for i, col in enumerate(df.columns):
                try:
                    feats = column_features(df[col])
                    X.append(feats)
                    y.append(normalize_label(headers[i]))
                except Exception:
                    pass
        except Exception:
            pass

    X_df = pd.DataFrame(X)
    y_series = pd.Series(y)

    print(f"[OK] Загружено {len(X_df)} образцов (колонок)")
    print(f"     Уникальных типов: {len(y_series.unique())}")
    print()

    # Распределение классов
    print("[*] Распределение типов колонок:")
    class_counts = y_series.value_counts()
    for label, count in class_counts.items():
        percentage = (count / len(y_series)) * 100
        print(f"   {label:15} : {count:4} ({percentage:5.2f}%)")
    print()

    # Разделяем на train/test
    X_train, X_test, y_train, y_test = train_test_split(
        X_df, y_series, test_size=0.2, random_state=42, stratify=y_series
    )

    print(f"[*] Разделение данных:")
    print(f"    Train: {len(X_train)} образцов")
    print(f"    Test:  {len(X_test)} образцов")
    print()

    # Предсказания
    y_pred = model.predict(X_test)
    y_pred_proba = model.predict_proba(X_test)

    # Общая точность
    accuracy = (y_pred == y_test).mean()
    print(f"[ACCURACY] ОБЩАЯ ТОЧНОСТЬ: {accuracy:.4f} ({accuracy*100:.2f}%)")
    print()

    # Точность по классам
    print("[*] ДЕТАЛЬНАЯ МЕТРИКА ПО КЛАССАМ:")
    print()
    report = classification_report(y_test, y_pred, output_dict=True, zero_division=0)

    # Сортируем по поддержке (support)
    classes = [(k, v) for k, v in report.items() if k not in ['accuracy', 'macro avg', 'weighted avg']]
    classes.sort(key=lambda x: x[1].get('support', 0), reverse=True)

    print(f"{'Класс':<15} {'Precision':>10} {'Recall':>10} {'F1-Score':>10} {'Support':>10}")
    print("-" * 60)

    for class_name, metrics in classes:
        print(f"{class_name:<15} "
              f"{metrics['precision']:>10.2f} "
              f"{metrics['recall']:>10.2f} "
              f"{metrics['f1-score']:>10.2f} "
              f"{int(metrics['support']):>10}")

    print("-" * 60)
    print(f"{'Macro Avg':<15} "
          f"{report['macro avg']['precision']:>10.2f} "
          f"{report['macro avg']['recall']:>10.2f} "
          f"{report['macro avg']['f1-score']:>10.2f} "
          f"{int(report['macro avg']['support']):>10}")

    print(f"{'Weighted Avg':<15} "
          f"{report['weighted avg']['precision']:>10.2f} "
          f"{report['weighted avg']['recall']:>10.2f} "
          f"{report['weighted avg']['f1-score']:>10.2f} "
          f"{int(report['weighted avg']['support']):>10}")
    print()

    # Проблемные классы (низкая точность)
    print("[WARNING] КЛАССЫ С НИЗКОЙ ТОЧНОСТЬЮ (F1 < 0.7):")
    low_f1_classes = [(k, v) for k, v in report.items()
                      if k not in ['accuracy', 'macro avg', 'weighted avg']
                      and v.get('f1-score', 0) < 0.7]

    if low_f1_classes:
        for class_name, metrics in low_f1_classes:
            print(f"   {class_name:<15} F1={metrics['f1-score']:.2f} "
                  f"(Precision={metrics['precision']:.2f}, Recall={metrics['recall']:.2f})")
    else:
        print("   Нет проблемных классов! Все классы имеют F1 >= 0.7")
    print()

    # Уверенность модели
    max_probas = y_pred_proba.max(axis=1)
    print("[*] УВЕРЕННОСТЬ МОДЕЛИ:")
    print(f"   Средняя уверенность: {max_probas.mean():.4f}")
    print(f"   Медианная уверенность: {np.median(max_probas):.4f}")
    print(f"   Мин. уверенность: {max_probas.min():.4f}")
    print(f"   Макс. уверенность: {max_probas.max():.4f}")
    print()

    # Распределение по уверенности
    high_conf = (max_probas >= 0.8).sum()
    med_conf = ((max_probas >= 0.5) & (max_probas < 0.8)).sum()
    low_conf = (max_probas < 0.5).sum()

    print(f"   Высокая уверенность (>=0.8): {high_conf} ({high_conf/len(max_probas)*100:.1f}%)")
    print(f"   Средняя уверенность (0.5-0.8): {med_conf} ({med_conf/len(max_probas)*100:.1f}%)")
    print(f"   Низкая уверенность (<0.5): {low_conf} ({low_conf/len(max_probas)*100:.1f}%)")
    print()

    # Ошибки
    errors = y_test != y_pred
    error_count = errors.sum()
    print(f"[ERRORS] ОШИБКИ: {error_count} из {len(y_test)} ({error_count/len(y_test)*100:.1f}%)")

    if error_count > 0:
        print()
        print("   Топ-5 частых ошибок:")
        error_pairs = [(y_test.iloc[i], y_pred[i]) for i in range(len(y_test)) if errors.iloc[i]]
        error_counter = Counter(error_pairs)
        for (true_label, pred_label), count in error_counter.most_common(5):
            print(f"      {true_label:<12} -> {pred_label:<12} : {count} раз")

    print()
    print("=" * 60)
    print("ОЦЕНКА ЗАВЕРШЕНА")
    print("=" * 60)


if __name__ == "__main__":
    # Определяем пути относительно скрипта
    current_dir = os.path.dirname(os.path.abspath(__file__))
    train_data_path = os.path.join(current_dir, "..", "train_data")
    model_path = os.path.join(current_dir, "..", "models", "column_classifier.pkl")

    evaluate_model(data_folder=train_data_path, model_path=model_path)
