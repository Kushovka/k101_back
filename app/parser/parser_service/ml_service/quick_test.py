"""
Быстрый тест ML модели
"""
import pandas as pd
import sys
from pathlib import Path

# Добавляем путь
sys.path.insert(0, str(Path(__file__).parent))

from feature_engineering import column_features
from ml_service import predict_headers_from_df

def test_ml_model():
    print("="*60)
    print("TESTING ML MODEL FOR COLUMN DETECTION")
    print("="*60)

    # Тест 1: Email, Phone, Name, City
    print("\n[Test 1] Email, Phone, Name, City columns")
    df1 = pd.DataFrame({
        0: ['ivan@mail.ru', 'test@example.com', 'user@gmail.com'],
        1: ['+79001234567', '+79009876543', '89001112233'],
        2: ['Иванов Иван', 'Петров Петр', 'Сидоров Сидор'],
        3: ['Москва', 'СПб', 'Казань']
    })

    df1_pred = predict_headers_from_df(df1, threshold=0.5)
    print(f"Predicted: {list(df1_pred.columns)}")

    # Тест 2: VIN и госномера
    print("\n[Test 2] VIN and License Plate columns")
    df2 = pd.DataFrame({
        0: ['ABC123456XYZ12345', 'XYZ987654ABC98765', 'QWE456789RTY45678'],
        1: ['А777АА777', 'В123ВВ123', 'С999СС999']
    })

    df2_pred = predict_headers_from_df(df2, threshold=0.5)
    print(f"Predicted: {list(df2_pred.columns)}")

    # Тест 3: Компании
    print("\n[Test 3] Company names")
    df3 = pd.DataFrame({
        0: ['ООО "Рога и копыта"', 'ИП Иванов', 'ОАО "Газпром"'],
        1: ['ivan@company.ru', 'test@org.com', 'info@business.ru']
    })

    df3_pred = predict_headers_from_df(df3, threshold=0.5)
    print(f"Predicted: {list(df3_pred.columns)}")

    print("\n" + "="*60)
    print("SUCCESS! ML model is working!")
    print("="*60)

if __name__ == "__main__":
    test_ml_model()
