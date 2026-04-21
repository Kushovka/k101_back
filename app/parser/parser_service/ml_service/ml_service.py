import os
import joblib
import pandas as pd

# Try relative import first, fall back to absolute
try:
    from .feature_engineering import column_features
    from .utils import read_file
except ImportError:
    from feature_engineering import column_features
    from utils import read_file

MODEL_PATH = os.path.join(os.path.dirname(__file__), "../models/column_classifier.pkl")

_model_cache = None

def load_model(model_path: str = MODEL_PATH):
    """Загружает обученную модель LightGBM, если она ещё не загружена"""
    global _model_cache
    if _model_cache is None:
        if not os.path.exists(model_path):
            raise FileNotFoundError(f"Model not found at {model_path}")
        _model_cache = joblib.load(model_path)
    return _model_cache


def predict_headers_from_df(df: pd.DataFrame, threshold: float = 0.7) -> pd.DataFrame:
    """
    Предсказывает заголовки для переданного DataFrame без хедера.
    Возвращает DataFrame с установленными заголовками.
    """
    model = load_model()

    # создаем фичи для каждой колонки
    X = pd.DataFrame([column_features(df[col]) for col in df.columns])

    preds = model.predict(X)
    probs = model.predict_proba(X)

    # если уверенность низкая — подставляем 'unknown'
    for i in range(len(preds)):
        if probs[i].max() < threshold:
            preds[i] = "unknown"

    df.columns = preds
    return df


def predict_headers_from_file(file_path: str, threshold: float = 0.7) -> pd.DataFrame:
    """
    Загружает CSV/XLSX файл, предсказывает заголовки и возвращает DataFrame.
    """
    df = read_file(file_path)
    df_pred = predict_headers_from_df(df, threshold=threshold)
    return df_pred
