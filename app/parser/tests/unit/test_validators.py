"""
Unit tests for Data Validators.
Tests email, phone, age, and gender validation (CRITICAL for data quality).
"""
import pytest
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from parser_service.utils.validators import DataValidator


@pytest.fixture
def validator():
    """Create DataValidator instance for testing."""
    return DataValidator()


# ============================================================================
# Email Validation Tests
# ============================================================================

@pytest.mark.unit
@pytest.mark.validation
@pytest.mark.critical
class TestEmailValidation:
    """Test email validation and normalization."""

    def test_validate_valid_email(self, validator):
        """Test validation of valid email addresses."""
        valid_emails = [
            "user@example.com",
            "test.user@example.com",
            "test+tag@example.co.uk",
            "user123@test-domain.com",
            "first.last@subdomain.example.com"
        ]

        for email in valid_emails:
            result = validator.validate_email(email)
            assert result is not None
            assert "@" in result

    def test_validate_email_normalization(self, validator):
        """Test email normalization to lowercase."""
        email = "Test.User@Example.COM"

        result = validator.validate_email(email)

        assert result == "test.user@example.com"

    def test_validate_invalid_email(self, validator):
        """Test invalid email formats return None."""
        invalid_emails = [
            "notanemail",
            "@example.com",
            "user@",
            "user @example.com",  # Space
            "user@.com",
            "user@@example.com",
            "",
            "user@domain,com",  # Comma instead of dot
        ]

        for email in invalid_emails:
            result = validator.validate_email(email)
            assert result is None

    def test_validate_email_none_input(self, validator):
        """Test None input returns None."""
        result = validator.validate_email(None)
        assert result is None

    def test_validate_email_nan_input(self, validator):
        """Test NaN input returns None."""
        import math
        result = validator.validate_email(math.nan)
        assert result is None

    def test_validate_email_preserves_plus(self, validator):
        """Test email with + sign is preserved (for Gmail aliases)."""
        email = "user+alias@gmail.com"

        result = validator.validate_email(email)

        assert result == "user+alias@gmail.com"
        assert "+" in result


# ============================================================================
# Phone Validation Tests (MOST CRITICAL)
# ============================================================================

@pytest.mark.unit
@pytest.mark.validation
@pytest.mark.critical
class TestPhoneValidation:
    """Test phone number validation for RU/KZ/BY/UA (CRITICAL)."""

    def test_validate_russian_phone_plus_format(self, validator):
        """Test Russian phone with +7 format."""
        phone = "+79001234567"

        result = validator.validate_phone(phone)

        assert result == "+79001234567"

    def test_validate_russian_phone_eight_format(self, validator):
        """Test Russian phone starting with 8 converts to +7."""
        phone = "89001234567"

        result = validator.validate_phone(phone)

        assert result == "+79001234567"

    def test_validate_russian_phone_seven_format(self, validator):
        """Test Russian phone starting with 7 converts to +7."""
        phone = "79001234567"

        result = validator.validate_phone(phone)

        assert result == "+79001234567"

    def test_validate_kazakhstan_phone(self, validator):
        """Test Kazakhstan phone number (+7 6xx or 7xx)."""
        phones = ["+77001234567", "77001234567"]

        for phone in phones:
            result = validator.validate_phone(phone)
            assert result is not None
            assert result.startswith("+7")

    def test_validate_belarus_phone(self, validator):
        """Test Belarus phone number (+375)."""
        phones = ["+375291234567", "375291234567"]

        for phone in phones:
            result = validator.validate_phone(phone)
            assert result is not None
            assert result.startswith("+375")

    def test_validate_ukraine_phone(self, validator):
        """Test Ukraine phone number (+380)."""
        phones = ["+380501234567", "380501234567"]

        for phone in phones:
            result = validator.validate_phone(phone)
            assert result is not None
            assert result.startswith("+380")

    def test_validate_phone_with_spaces(self, validator):
        """Test phone number with spaces is normalized."""
        phone = "+7 900 123 45 67"

        result = validator.validate_phone(phone)

        assert result == "+79001234567"
        assert " " not in result

    def test_validate_phone_with_dashes(self, validator):
        """Test phone number with dashes is normalized."""
        phone = "+7-900-123-45-67"

        result = validator.validate_phone(phone)

        assert result == "+79001234567"
        assert "-" not in result

    def test_validate_phone_with_brackets(self, validator):
        """Test phone number with brackets is normalized."""
        phone = "+7(900)123-45-67"

        result = validator.validate_phone(phone)

        assert result == "+79001234567"

    def test_validate_invalid_phone(self, validator):
        """Test invalid phone numbers return None."""
        invalid_phones = [
            "123",  # Too short
            "notaphone",
            "",
            "+7900",  # Too short
            "900",  # Too short
            "12345678901234",  # Too long
        ]

        for phone in invalid_phones:
            result = validator.validate_phone(phone)
            assert result is None, f"Expected None for '{phone}', got '{result}'"

    def test_validate_phone_none_input(self, validator):
        """Test None input returns None."""
        result = validator.validate_phone(None)
        assert result is None

    def test_validate_phone_nan_input(self, validator):
        """Test NaN input returns None."""
        import math
        result = validator.validate_phone(math.nan)
        assert result is None

    def test_validate_phone_e164_format(self, validator):
        """Test output is always in E.164 format."""
        phones_and_expected = [
            ("89001234567", "+79001234567"),
            ("+7 (900) 123-45-67", "+79001234567"),
            ("8 900 123 45 67", "+79001234567"),
        ]

        for phone, expected in phones_and_expected:
            result = validator.validate_phone(phone)
            assert result == expected


# ============================================================================
# Age Validation Tests
# ============================================================================

@pytest.mark.unit
@pytest.mark.validation
class TestAgeValidation:
    """Test age validation (1-120 range)."""

    def test_validate_valid_age_integer(self, validator):
        """Test valid age integers."""
        valid_ages = [1, 18, 30, 65, 100, 120]

        for age in valid_ages:
            result = validator.validate_age(age)
            assert result == age

    def test_validate_valid_age_string(self, validator):
        """Test valid age as string converts to int."""
        age = "30"

        result = validator.validate_age(age)

        assert result == 30
        assert isinstance(result, int)

    def test_validate_age_float_converts_to_int(self, validator):
        """Test age as float converts to int."""
        age = 30.7

        result = validator.validate_age(age)

        assert result == 30

    def test_validate_age_too_low(self, validator):
        """Test age below 1 returns None."""
        invalid_ages = [0, -1, -100]

        for age in invalid_ages:
            result = validator.validate_age(age)
            assert result is None

    def test_validate_age_too_high(self, validator):
        """Test age above 120 returns None."""
        invalid_ages = [121, 200, 999]

        for age in invalid_ages:
            result = validator.validate_age(age)
            assert result is None

    def test_validate_age_boundary_values(self, validator):
        """Test age boundary values (1 and 120)."""
        assert validator.validate_age(1) == 1
        assert validator.validate_age(120) == 120

    def test_validate_age_invalid_string(self, validator):
        """Test invalid age string returns None."""
        invalid_ages = ["not_a_number", "abc", ""]

        for age in invalid_ages:
            result = validator.validate_age(age)
            assert result is None

    def test_validate_age_none_input(self, validator):
        """Test None input returns None."""
        result = validator.validate_age(None)
        assert result is None

    def test_validate_age_nan_input(self, validator):
        """Test NaN input returns None."""
        import math
        result = validator.validate_age(math.nan)
        assert result is None


# ============================================================================
# Gender Validation Tests
# ============================================================================

@pytest.mark.unit
@pytest.mark.validation
class TestGenderValidation:
    """Test gender validation and normalization."""

    def test_validate_gender_russian_male(self, validator):
        """Test Russian male gender variants."""
        male_variants = ["М", "м", "муж", "МУЖ", "мужской", "МУЖСКОЙ", "мужчина"]

        for variant in male_variants:
            result = validator.validate_gender(variant)
            assert result == "male"

    def test_validate_gender_russian_female(self, validator):
        """Test Russian female gender variants."""
        female_variants = ["Ж", "ж", "жен", "ЖЕН", "женский", "ЖЕНСКИЙ", "женщина"]

        for variant in female_variants:
            result = validator.validate_gender(variant)
            assert result == "female"

    def test_validate_gender_english_male(self, validator):
        """Test English male gender variants."""
        male_variants = ["M", "m", "male", "MALE", "Male"]

        for variant in male_variants:
            result = validator.validate_gender(variant)
            assert result == "male"

    def test_validate_gender_english_female(self, validator):
        """Test English female gender variants."""
        female_variants = ["F", "f", "female", "FEMALE", "Female"]

        for variant in female_variants:
            result = validator.validate_gender(variant)
            assert result == "female"

    def test_validate_gender_case_insensitive(self, validator):
        """Test gender validation is case-insensitive."""
        assert validator.validate_gender("MALE") == "male"
        assert validator.validate_gender("Male") == "male"
        assert validator.validate_gender("female") == "female"
        assert validator.validate_gender("FEMALE") == "female"

    def test_validate_gender_extraction_from_text(self, validator):
        """Test gender extraction from text with keywords."""
        texts_and_expected = [
            ("мужской", "male"),
            ("женский", "female"),
            ("пол мужчина", "male"),  # Contains "муж"
            ("текст женщина", "female"),  # Contains "жен"
        ]

        for text, expected in texts_and_expected:
            result = validator.validate_gender(text)
            assert result == expected

    def test_validate_gender_invalid(self, validator):
        """Test invalid gender values return None."""
        invalid_genders = [
            "invalid",
            "other",
            "unknown",
            "",
            "123",
            "x"
        ]

        for gender in invalid_genders:
            result = validator.validate_gender(gender)
            assert result is None

    def test_validate_gender_none_input(self, validator):
        """Test None input returns None."""
        result = validator.validate_gender(None)
        assert result is None

    def test_validate_gender_nan_input(self, validator):
        """Test NaN input returns None."""
        import math
        result = validator.validate_gender(math.nan)
        assert result is None
