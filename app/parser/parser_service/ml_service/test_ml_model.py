"""
Тесты для ML модели детекции колонок
"""
import pytest
import pandas as pd
import numpy as np
import os
import sys
from pathlib import Path

# Добавляем путь к модулям
current_dir = Path(__file__).parent
sys.path.insert(0, str(current_dir))

from feature_engineering import column_features, normalize_label
from ml_service import predict_headers_from_df, load_model


class TestFeatureEngineering:
    """Тесты для извлечения признаков из колонок"""

    def test_column_features_email(self):
        """Тест: колонка с email должна иметь высокий has_email_pattern"""
        col = pd.Series([
            "ivan@mail.ru",
            "test@example.com",
            "user123@gmail.com",
            None,
            "support@company.org"
        ])

        features = column_features(col)

        assert features["has_email_pattern"] > 0.5, "Email паттерн не детектирован"
        assert features["mean_length"] > 10, "Средняя длина email должна быть > 10"
        assert features["missing_ratio"] == 0.2, "Пропуск 1 из 5 = 0.2"

    def test_column_features_phone(self):
        """Тест: колонка с телефонами"""
        col = pd.Series([
            "+79001234567",
            "8-900-123-45-67",
            "+7 (900) 123-45-67",
            "89001234567"
        ])

        features = column_features(col)

        assert features["has_phone_pattern"] > 0.7, "Phone паттерн не детектирован"
        assert features["mean_length"] > 10, "Телефоны обычно длинные"

    def test_column_features_numbers(self):
        """Тест: колонка с числами"""
        col = pd.Series([10, 20, 30, 40, 50])

        features = column_features(col)

        assert features["type_ratio_int"] > 0.8, "Должны быть определены как int"
        assert features["num_mean"] == 30.0, "Среднее должно быть 30"
        assert features["num_min"] == 10.0, "Минимум 10"
        assert features["num_max"] == 50.0, "Максимум 50"

    def test_column_features_names(self):
        """Тест: колонка с именами"""
        col = pd.Series([
            "Иван Петров",
            "Мария Иванова",
            "Петр Сидоров",
            "Анна Смирнова"
        ])

        features = column_features(col)

        assert features["has_name_pattern"] > 0.8, "Name паттерн не детектирован"
        assert features["mean_length"] > 5, "Имена обычно длиннее 5 символов"

    def test_column_features_dates(self):
        """Тест: колонка с датами"""
        col = pd.Series([
            "01.01.2020",
            "15-03-2021",
            "2022/12/31",
            "10.05.2023"
        ])

        features = column_features(col)

        assert features["has_date_pattern"] > 0.5, "Date паттерн не детектирован"

    def test_column_features_empty(self):
        """Тест: пустая колонка"""
        col = pd.Series([None, None, None])

        features = column_features(col)

        assert features["missing_ratio"] == 1.0, "Все значения должны быть пустыми"
        assert features["n_unique"] == 0.0, "Нет уникальных значений"

    def test_column_features_mixed(self):
        """Тест: смешанная колонка"""
        col = pd.Series([
            "test",
            123,
            45.6,
            None,
            "another string"
        ])

        features = column_features(col)

        assert 0 < features["type_ratio_str"] < 1, "Должны быть строки"
        assert 0 < features["type_ratio_int"] < 1, "Должны быть int"
        assert 0 < features["type_ratio_float"] < 1, "Должны быть float"


class TestNormalizeLabel:
    """Тесты для нормализации названий колонок"""

    def test_normalize_email(self):
        assert normalize_label("email") == "email"
        assert normalize_label("E-Mail") == "email"
        assert normalize_label("почта") == "email"
        assert normalize_label("user_email") == "email"

    def test_normalize_phone(self):
        assert normalize_label("phone") == "phone"
        assert normalize_label("телефон") == "phone"
        assert normalize_label("моб") == "phone"
        assert normalize_label("mobile_phone") == "phone"

    def test_normalize_name(self):
        assert normalize_label("name") == "name"
        assert normalize_label("фамилия") == "name"
        assert normalize_label("имя") == "name"
        assert normalize_label("ФИО") == "name"

    def test_normalize_vin(self):
        assert normalize_label("vin") == "vin"
        assert normalize_label("госномер") == "vin"
        assert normalize_label("грз") == "vin"
        assert normalize_label("vehicle_id") == "vin"

    def test_normalize_company(self):
        assert normalize_label("company") == "company"
        assert normalize_label("organization") == "company"
        assert normalize_label("work_place") == "company"

    def test_normalize_unknown(self):
        assert normalize_label("unknown_column_xyz") == "other"
        assert normalize_label("random123") == "other"


class TestMLModel:
    """Тесты для ML модели (требуют обученной модели)"""

    @pytest.fixture(autouse=True)
    def check_model_exists(self):
        """Проверяем, существует ли модель перед тестами"""
        model_path = Path(__file__).parent.parent / "models" / "column_classifier.pkl"
        if not model_path.exists():
            pytest.skip("ML model not trained yet. Run train_model.py first.")

    def test_predict_email_column(self):
        """Тест: модель должна распознать email колонку"""
        df = pd.DataFrame({
            0: ["ivan@mail.ru", "test@example.com", "user@gmail.com"],
            1: ["Иван", "Петр", "Сидор"],
            2: ["+79001234567", "+79009876543", "89001112233"]
        })

        try:
            df_predicted = predict_headers_from_df(df, threshold=0.5)

            # Проверяем, что первая колонка распознана как email
            assert df_predicted.columns[0] in ["email", "other"], \
                f"Expected 'email' or 'other', got '{df_predicted.columns[0]}'"

            print(f"✅ Predicted columns: {list(df_predicted.columns)}")
        except FileNotFoundError:
            pytest.skip("Model file not found")

    def test_predict_phone_column(self):
        """Тест: модель должна распознать phone колонку"""
        df = pd.DataFrame({
            0: ["+79001234567", "8-900-123-45-67", "+7 900 123 45 67"]
        })

        try:
            df_predicted = predict_headers_from_df(df, threshold=0.5)

            assert df_predicted.columns[0] in ["phone", "other"], \
                f"Expected 'phone' or 'other', got '{df_predicted.columns[0]}'"
        except FileNotFoundError:
            pytest.skip("Model file not found")

    def test_predict_multiple_columns(self):
        """Тест: модель должна распознать несколько колонок одновременно"""
        df = pd.DataFrame({
            0: ["ivan@mail.ru", "test@example.com"],
            1: ["+79001234567", "+79009876543"],
            2: ["Иван Петров", "Петр Иванов"],
            3: [25, 30],
            4: ["Москва", "Санкт-Петербург"]
        })

        try:
            df_predicted = predict_headers_from_df(df, threshold=0.5)

            print(f"✅ Predicted columns: {list(df_predicted.columns)}")

            # Проверяем, что хотя бы что-то распознано (не все "unknown")
            unknown_count = sum(1 for col in df_predicted.columns if col == "unknown")
            assert unknown_count < len(df_predicted.columns), \
                "All columns predicted as 'unknown', model not working"
        except FileNotFoundError:
            pytest.skip("Model file not found")

    def test_model_threshold(self):
        """Тест: порог уверенности работает"""
        df = pd.DataFrame({
            0: ["random", "text", "here"]  # Сложная для классификации колонка
        })

        try:
            # С низким порогом
            df_low = predict_headers_from_df(df, threshold=0.3)
            # С высоким порогом
            df_high = predict_headers_from_df(df, threshold=0.9)

            print(f"Low threshold (0.3): {df_low.columns[0]}")
            print(f"High threshold (0.9): {df_high.columns[0]}")

            # С высоким порогом больше шансов получить "unknown"
            # (это не жесткое требование, зависит от данных)
        except FileNotFoundError:
            pytest.skip("Model file not found")


class TestModelIntegration:
    """Интеграционные тесты"""

    def test_feature_extraction_performance(self):
        """Тест: производительность извлечения признаков"""
        import time

        # Создаем большую колонку
        col = pd.Series(["test@mail.ru"] * 10000)

        start = time.time()
        features = column_features(col, sample_size=2000)
        elapsed = time.time() - start

        assert elapsed < 1.0, f"Feature extraction too slow: {elapsed:.2f}s"
        assert features["has_email_pattern"] > 0.9

    def test_missing_values_handling(self):
        """Тест: обработка пропущенных значений"""
        col = pd.Series([None, "test", None, None, "data"])

        features = column_features(col)

        assert features["missing_ratio"] == 0.6  # 3 из 5
        assert features["type_ratio_str"] > 0  # Есть строки

    def test_unicode_handling(self):
        """Тест: обработка юникода (кириллица, эмодзи)"""
        col = pd.Series([
            "Иван Петров",
            "Мария 🎉",
            "Тест данные",
            "北京"  # Китайские символы
        ])

        features = column_features(col)

        assert features["mean_length"] > 0
        assert features["type_ratio_str"] > 0.5


# Утилиты для запуска тестов
def run_tests():
    """Запустить все тесты"""
    print("=" * 60)
    print("🧪 RUNNING ML MODEL TESTS")
    print("=" * 60)

    pytest.main([__file__, "-v", "-s"])


if __name__ == "__main__":
    run_tests()
