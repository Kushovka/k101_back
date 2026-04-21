import os
import pandas as pd
import numpy as np
import joblib
from feature_engineering import column_features


def predict_headers(file_path, model_path="models/column_classifier.pkl", threshold=0.5):
    model = joblib.load(model_path)

    ext = os.path.splitext(file_path)[1].lower()
    if ext == ".csv":
        df = pd.read_csv(file_path, header=None, on_bad_lines="skip")
    elif ext in [".xls", ".xlsx"]:
        df = pd.read_excel(file_path, header=None)
    else:
        raise ValueError("Unsupported file type")

    X = [column_features(df[col]) for col in df.columns]
    X_df = pd.DataFrame(X)

    preds = np.array(model.predict(X_df))
    probs = np.array(model.predict_proba(X_df))
    max_probs = probs.max(axis=1)

    preds[max_probs < threshold] = "unknown"

    results = pd.DataFrame({
        "column_index": df.columns,
        "predicted_label": preds,
        "confidence": max_probs
    })

    df.columns = preds

    return df, results
