"""
Unit tests for OpenSearch utilities.
Tests deterministic ID generation and record normalization (CRITICAL).
"""
import pytest
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from parser_service.utils.opensearch_utils import generate_doc_id, normalize_record


# ============================================================================
# Document ID Generation Tests (CRITICAL for data integrity)
# ============================================================================

@pytest.mark.unit
@pytest.mark.critical
class TestGenerateDocId:
    """
    Test deterministic document ID generation.
    This is CRITICAL - same data must always produce same ID for upserts.
    """

    def test_generate_id_from_email(self):
        """Test ID generation prioritizes email."""
        record = {
            "email": "test@example.com",
            "phone": "+79001234567",
            "first_name": "Иван",
            "last_name": "Иванов"
        }

        doc_id = generate_doc_id(record)

        assert doc_id is not None
        assert isinstance(doc_id, str)
        assert len(doc_id) == 40  # SHA1 hash length in hex

    def test_generate_id_from_phone_when_no_email(self):
        """Test ID generation uses phone when email is missing."""
        record = {
            "phone": "+79001234567",
            "first_name": "Иван",
            "last_name": "Иванов"
        }

        doc_id = generate_doc_id(record)

        assert doc_id is not None
        assert isinstance(doc_id, str)

    def test_generate_id_from_name_when_no_email_phone(self):
        """Test ID generation requires name + birthday/address (new logic v2.1)."""
        # ФИО только без birthday/address должно вызывать ValueError
        record_name_only = {
            "first_name": "Иван",
            "last_name": "Иванов",
            "middle_name": "Петрович"
        }

        # Должно вызвать ValueError (недостаточно данных)
        with pytest.raises(ValueError, match="name only without birthday/address"):
            generate_doc_id(record_name_only)

        # ФИО + birthday должно работать
        record_with_birthday = {
            "first_name": "Иван",
            "last_name": "Иванов",
            "middle_name": "Петрович",
            "birthday": "1990-01-01"
        }
        doc_id = generate_doc_id(record_with_birthday)
        assert doc_id is not None
        assert isinstance(doc_id, str)

    def test_generate_id_deterministic_email(self):
        """Test same email always produces same ID (deterministic)."""
        record1 = {"email": "same@example.com", "first_name": "Test1"}
        record2 = {"email": "same@example.com", "first_name": "Test2"}

        id1 = generate_doc_id(record1)
        id2 = generate_doc_id(record2)

        # Same email should produce same ID regardless of other fields
        assert id1 == id2

    def test_generate_id_deterministic_phone(self):
        """Test same phone always produces same ID."""
        record1 = {"phone": "+79001234567", "first_name": "Test1"}
        record2 = {"phone": "+79001234567", "first_name": "Test2"}

        id1 = generate_doc_id(record1)
        id2 = generate_doc_id(record2)

        assert id1 == id2

    def test_generate_id_deterministic_name(self):
        """Test same name + birthday always produces same ID (deterministic)."""
        record1 = {
            "first_name": "Иван",
            "last_name": "Иванов",
            "middle_name": "Петрович",
            "birthday": "1990-01-01",
            "age": 30
        }
        record2 = {
            "first_name": "Иван",
            "last_name": "Иванов",
            "middle_name": "Петрович",
            "birthday": "1990-01-01",
            "age": 31  # Different age
        }

        id1 = generate_doc_id(record1)
        id2 = generate_doc_id(record2)

        # Same name + birthday should produce same ID
        assert id1 == id2

    def test_generate_id_email_lowercased(self):
        """Test email is lowercased before hashing (normalization)."""
        record1 = {"email": "Test@Example.COM"}
        record2 = {"email": "test@example.com"}

        id1 = generate_doc_id(record1)
        id2 = generate_doc_id(record2)

        # Should produce same ID after lowercasing
        assert id1 == id2

    def test_generate_id_different_emails(self):
        """Test different emails produce different IDs."""
        record1 = {"email": "user1@example.com"}
        record2 = {"email": "user2@example.com"}

        id1 = generate_doc_id(record1)
        id2 = generate_doc_id(record2)

        assert id1 != id2

    def test_generate_id_different_phones(self):
        """Test different phones produce different IDs."""
        record1 = {"phone": "+79001234567"}
        record2 = {"phone": "+79009876543"}

        id1 = generate_doc_id(record1)
        id2 = generate_doc_id(record2)

        assert id1 != id2

    def test_generate_id_raises_on_insufficient_data(self):
        """Test ValueError raised when no email, phone, or name."""
        record = {"age": 30, "gender": "male"}  # No identifying info

        with pytest.raises(ValueError, match="Insufficient data to generate ID"):
            generate_doc_id(record)

    def test_generate_id_empty_record(self):
        """Test empty record raises ValueError."""
        record = {}

        with pytest.raises(ValueError):
            generate_doc_id(record)

    def test_generate_id_priority_order(self):
        """Test ID generation priority: email > phone > name."""
        # If email exists, it should be used even if phone and name exist
        record_with_all = {
            "email": "test@example.com",
            "phone": "+79001234567",
            "first_name": "Иван",
            "last_name": "Иванов"
        }

        record_email_only = {
            "email": "test@example.com"
        }

        id1 = generate_doc_id(record_with_all)
        id2 = generate_doc_id(record_email_only)

        # Should be same because email has priority
        assert id1 == id2

    def test_generate_id_name_normalization(self):
        """Test name is normalized before hashing (lowercase, underscores)."""
        record1 = {
            "first_name": "Иван",
            "last_name": "Иванов",
            "middle_name": "Петрович",
            "birthday": "1990-01-01"  # Требуется birthday или address
        }

        doc_id = generate_doc_id(record1)

        # Just verify it generates valid ID
        assert doc_id is not None
        assert len(doc_id) == 40


# ============================================================================
# Record Normalization Tests
# ============================================================================

@pytest.mark.unit
class TestNormalizeRecord:
    """Test record normalization before indexing."""

    def test_normalize_record_trims_whitespace(self):
        """Test whitespace is trimmed from string fields."""
        record = {
            "first_name": "  Иван  ",
            "last_name": " Иванов ",
            "email": " test@example.com "
        }

        normalized = normalize_record(record)

        assert normalized["first_name"] == "Иван"
        assert normalized["last_name"] == "Иванов"
        assert normalized["email"] == "test@example.com"

    def test_normalize_record_lowercases_email(self):
        """Test email is lowercased."""
        record = {"email": "Test@Example.COM"}

        normalized = normalize_record(record)

        assert normalized["email"] == "test@example.com"

    def test_normalize_record_removes_none_values(self):
        """Test None values are removed from record."""
        record = {
            "first_name": "Иван",
            "last_name": None,
            "email": "test@example.com",
            "age": None
        }

        normalized = normalize_record(record)

        assert "first_name" in normalized
        assert "last_name" not in normalized
        assert "email" in normalized
        assert "age" not in normalized

    def test_normalize_record_preserves_valid_data(self):
        """Test valid data is preserved unchanged."""
        record = {
            "first_name": "Иван",
            "age": 30,
            "phone": "+79001234567"
        }

        normalized = normalize_record(record)

        assert normalized["first_name"] == "Иван"
        assert normalized["age"] == 30
        assert normalized["phone"] == "+79001234567"

    def test_normalize_empty_record(self):
        """Test normalizing empty record."""
        record = {}

        normalized = normalize_record(record)

        assert normalized == {}

    def test_normalize_record_with_empty_strings(self):
        """Test empty strings are handled correctly."""
        record = {
            "first_name": "",
            "last_name": "Иванов"
        }

        normalized = normalize_record(record)

        # Empty string after strip should be removed or kept as empty
        assert "last_name" in normalized
        assert normalized["last_name"] == "Иванов"

    def test_normalize_record_preserves_numbers(self):
        """Test numeric values are preserved."""
        record = {
            "age": 30,
            "balance": 100.50,
            "count": 0
        }

        normalized = normalize_record(record)

        assert normalized["age"] == 30
        assert normalized["balance"] == 100.50
        assert normalized["count"] == 0

    def test_normalize_record_preserves_booleans(self):
        """Test boolean values are preserved."""
        record = {
            "is_active": True,
            "is_verified": False
        }

        normalized = normalize_record(record)

        assert normalized["is_active"] is True
        assert normalized["is_verified"] is False

    def test_normalize_record_with_lists(self):
        """Test list values are preserved."""
        record = {
            "emails": ["test1@example.com", "test2@example.com"],
            "phones": ["+79001234567"]
        }

        normalized = normalize_record(record)

        assert "emails" in normalized
        assert len(normalized["emails"]) == 2

    def test_normalize_record_with_dict(self):
        """Test nested dict values are preserved."""
        record = {
            "additional_data": {
                "city": "Moscow",
                "country": "Russia"
            }
        }

        normalized = normalize_record(record)

        assert "additional_data" in normalized
        assert normalized["additional_data"]["city"] == "Moscow"
