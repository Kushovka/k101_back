"""
Unit tests for PasswordHandler.
Tests password hashing and verification.
"""
import pytest

from utils.password import PasswordHandler


@pytest.mark.unit
@pytest.mark.auth
class TestPasswordHandler:
    """Test password hashing and verification."""

    def test_hash_password(self):
        """Test password hashing produces non-empty hash."""
        password = "MySecretPassword123"

        password_hash = PasswordHandler.hash_password(password)

        assert password_hash is not None
        assert isinstance(password_hash, str)
        assert len(password_hash) > 0
        assert password_hash != password  # Hash should differ from plain text

    def test_hash_password_different_each_time(self):
        """Test that hashing same password produces different hashes (salt)."""
        password = "SamePassword123"

        hash1 = PasswordHandler.hash_password(password)
        hash2 = PasswordHandler.hash_password(password)

        # Hashes should be different due to random salt
        assert hash1 != hash2

    def test_verify_password_correct(self):
        """Test verifying correct password returns True."""
        password = "CorrectPassword123"
        password_hash = PasswordHandler.hash_password(password)

        result = PasswordHandler.verify_password(password, password_hash)

        assert result is True

    def test_verify_password_incorrect(self):
        """Test verifying incorrect password returns False."""
        correct_password = "CorrectPassword123"
        wrong_password = "WrongPassword456"
        password_hash = PasswordHandler.hash_password(correct_password)

        result = PasswordHandler.verify_password(wrong_password, password_hash)

        assert result is False

    def test_verify_password_case_sensitive(self):
        """Test password verification is case-sensitive."""
        password = "CaseSensitive123"
        password_hash = PasswordHandler.hash_password(password)

        result = PasswordHandler.verify_password("casesensitive123", password_hash)

        assert result is False

    def test_hash_empty_password(self):
        """Test hashing empty password still produces hash."""
        password = ""

        password_hash = PasswordHandler.hash_password(password)

        assert password_hash is not None
        assert isinstance(password_hash, str)
        assert PasswordHandler.verify_password("", password_hash)

    def test_hash_special_characters(self):
        """Test hashing password with special characters."""
        password = "P@ssw0rd!#$%^&*()"

        password_hash = PasswordHandler.hash_password(password)

        assert PasswordHandler.verify_password(password, password_hash)

    def test_hash_unicode_password(self):
        """Test hashing password with unicode characters."""
        password = "Пароль123!密码"

        password_hash = PasswordHandler.hash_password(password)

        assert PasswordHandler.verify_password(password, password_hash)

    def test_verify_password_with_whitespace(self):
        """Test that whitespace in password matters."""
        password = "password with spaces"
        password_hash = PasswordHandler.hash_password(password)

        # Extra space should fail
        assert not PasswordHandler.verify_password("password  with spaces", password_hash)
        # Correct spacing should pass
        assert PasswordHandler.verify_password("password with spaces", password_hash)
