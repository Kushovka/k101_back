"""
Pytest fixtures for Parser tests.
"""
import pytest
import sys
import os
from pathlib import Path

# Add parent directory to path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@pytest.fixture
def sample_csv_file(tmp_path):
    """Create a sample CSV file for testing."""
    csv_content = """first_name,last_name,email,phone,age,gender
Иван,Иванов,ivan@example.com,+79001234567,30,М
Мария,Петрова,maria@test.com,+79009876543,25,Ж
Алексей,Сидоров,alex@mail.ru,+77001234567,35,муж
"""
    file_path = tmp_path / "test.csv"
    file_path.write_text(csv_content, encoding="utf-8")
    return str(file_path)


@pytest.fixture
def sample_json_file(tmp_path):
    """Create a sample JSON file for testing."""
    import json

    data = [
        {
            "first_name": "Иван",
            "last_name": "Иванов",
            "email": "ivan@example.com",
            "phone": "+79001234567",
            "age": 30,
            "gender": "М"
        },
        {
            "first_name": "Мария",
            "last_name": "Петрова",
            "email": "maria@test.com",
            "phone": "+79009876543",
            "age": 25,
            "gender": "Ж"
        }
    ]

    file_path = tmp_path / "test.json"
    file_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return str(file_path)


@pytest.fixture
def mock_opensearch(mocker):
    """Mock OpenSearch client."""
    mock = mocker.Mock()
    mock.bulk = mocker.AsyncMock(return_value={
        "errors": False,
        "items": []
    })
    mock.index = mocker.AsyncMock(return_value={"result": "created"})
    return mock
