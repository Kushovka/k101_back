"""
ML Service for Column Detection

This package provides machine learning-based column type detection for CSV/Excel files.
"""

from .ml_service import load_model, predict_headers_from_df, predict_headers_from_file

__all__ = [
    'load_model',
    'predict_headers_from_df',
    'predict_headers_from_file'
]
