import argparse
import os
import pandas as pd
from predictor import predict_headers


def main():
    parser = argparse.ArgumentParser(description="Predict headers for unlabeled files")
    parser.add_argument("input_file", help="Path to CSV or Excel file")
    parser.add_argument("--model", default="models/column_classifier.pkl", help="Path to trained model")
    parser.add_argument("--output", help="Path to save processed file (optional)")
    parser.add_argument("--threshold", type=float, default=0.7, help="Confidence threshold for predictions")
    args = parser.parse_args()

    input_path = args.input_file
    model_path = args.model
    output_path = args.output

    if not os.path.exists(input_path):
        print(f"❌ File not found: {input_path}")
        return

    print(f"🔍 Predicting headers for {input_path} using model {model_path} ...")

    try:
        df, results = predict_headers(input_path, model_path=model_path, threshold=args.threshold)
    except Exception as e:
        print(f"❌ Prediction failed: {e}")
        return

    # Определяем формат сохранения
    if output_path is None:
        base, ext = os.path.splitext(input_path)
        output_path = f"{base}_predicted{ext}"

    # Сохраняем результат в том же формате
    try:
        if output_path.endswith(".xlsx") or output_path.endswith(".xls"):
            with pd.ExcelWriter(output_path, engine="openpyxl") as writer:
                df.to_excel(writer, index=False, sheet_name="data_with_predicted_headers")
                results.to_excel(writer, index=False, sheet_name="header_predictions")
        else:
            df.to_csv(output_path, index=False)
            results_path = output_path.replace(".csv", "_predictions.csv")
            results.to_csv(results_path, index=False)
    except Exception as e:
        print(f"⚠️ Error saving file: {e}")
        return

    print(f"✅ Headers predicted and saved to: {output_path}")


if __name__ == "__main__":
    main()
