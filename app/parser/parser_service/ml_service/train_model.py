import os
import time
import pandas as pd
import numpy as np
import joblib
import logging
from lightgbm import LGBMClassifier
from sklearn.model_selection import train_test_split
from sklearn.metrics import accuracy_score
from tqdm import tqdm
from feature_engineering import column_features, normalize_label
import chardet


def setup_logger():
    os.makedirs("models", exist_ok=True)
    log_path = os.path.join("models", "train.log")

    logger = logging.getLogger("train_model")
    logger.setLevel(logging.INFO)

    fh = logging.FileHandler(log_path, encoding="utf-8")
    fh.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
    logger.addHandler(fh)

    ch = logging.StreamHandler()
    ch.setFormatter(logging.Formatter("%(message)s"))
    logger.addHandler(ch)

    return logger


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


def train_from_folder(data_folder="train_data", model_save_path="models/column_classifier.pkl"):
    logger = setup_logger()
    logger.info(f"Starting training on folder: {data_folder}")

    X, y = [], []

    files = [f for f in os.listdir(data_folder) if f.endswith((".csv", ".xlsx", ".xls"))]
    for file in tqdm(files, desc="Processing files"):
        path = os.path.join(data_folder, file)
        try:
            df = read_file_with_detect(path)
        except Exception as e:
            logger.error(f"Error reading {file}: {e}")
            continue

        headers = df.columns
        df.columns = list(range(len(headers)))

        for i, col in enumerate(df.columns):
            try:
                feats = column_features(df[col])
                X.append(feats)
                y.append(normalize_label(headers[i]))
            except Exception as e:
                logger.warning(f"Skipping column {i} in {file}: {e}")

    if not X:
        logger.error("No data was loaded. Training aborted.")
        return

    X_df = pd.DataFrame(X)
    y_series = pd.Series(y)

    logger.info(f"Loaded {len(X_df)} samples across {len(y_series.unique())} unique labels.")

    X_train, X_val, y_train, y_val = train_test_split(X_df, y_series, test_size=0.2, random_state=42)

    model = LGBMClassifier(
        n_estimators=1000,
        random_state=42,
        num_leaves=64,
        learning_rate=0.05,
        max_depth=-1,
        min_data_in_leaf=5,
        subsample=0.8,
        colsample_bytree=0.8
    )

    start = time.time()
    logger.info("Training model...")
    model.fit(X_train, y_train)
    logger.info(f"Training done in {time.time() - start:.2f}s")

    y_pred = np.array(model.predict(X_val))
    acc = accuracy_score(y_val, y_pred)
    logger.info(f"Validation Accuracy: {acc:.4f}")

    joblib.dump(model, model_save_path)
    logger.info(f"Model saved to {model_save_path}")
    logger.info("Training completed ✅")


if __name__ == "__main__":
    # Определяем путь к папке train_data относительно этого скрипта
    current_dir = os.path.dirname(os.path.abspath(__file__))
    train_data_path = os.path.join(current_dir, "..", "train_data")
    model_save_path = os.path.join(current_dir, "..", "models", "column_classifier.pkl")

    train_from_folder(data_folder=train_data_path, model_save_path=model_save_path)
