"""
Unit tests for JWTHandler.
Tests JWT token creation, decoding, and validation.
"""
import pytest
from datetime import timedelta
from fastapi import HTTPException

from utils.jwt_handler import JWTHandler


@pytest.mark.unit
@pytest.mark.auth
class TestJWTHandler:
    """Test JWT token operations."""

    def test_create_access_token(self):
        """Test access token creation with correct payload."""
        data = {"sub": "123", "username": "testuser", "role": "user"}

        token = JWTHandler.create_access_token(data=data)

        assert token is not None
        assert isinstance(token, str)

        # Decode and verify
        payload = JWTHandler.decode_token(token)
        assert payload["sub"] == "123"
        assert payload["username"] == "testuser"
        assert payload["role"] == "user"
        assert payload["type"] == "access"
        assert "exp" in payload

    def test_create_refresh_token(self):
        """Test refresh token creation."""
        data = {"sub": "123", "username": "testuser"}

        token = JWTHandler.create_refresh_token(data=data)

        assert token is not None
        assert isinstance(token, str)

        # Decode and verify
        payload = JWTHandler.decode_token(token)
        assert payload["sub"] == "123"
        assert payload["username"] == "testuser"
        assert payload["type"] == "refresh"

    def test_create_token_with_custom_expiration(self):
        """Test token creation with custom expiration time."""
        data = {"sub": "123"}
        expires_delta = timedelta(minutes=60)

        token = JWTHandler.create_access_token(
            data=data,
            expires_delta=expires_delta
        )

        payload = JWTHandler.decode_token(token)
        assert "exp" in payload

    def test_decode_valid_token(self):
        """Test decoding a valid token."""
        data = {"sub": "123", "username": "testuser"}
        token = JWTHandler.create_access_token(data=data)

        payload = JWTHandler.decode_token(token)

        assert payload is not None
        assert payload["sub"] == "123"
        assert payload["username"] == "testuser"

    def test_decode_invalid_token(self):
        """Test decoding an invalid token raises HTTPException."""
        with pytest.raises(HTTPException) as exc_info:
            JWTHandler.decode_token("invalid_token_string")

        assert exc_info.value.status_code == 401

    def test_decode_expired_token(self):
        """Test decoding an expired token raises HTTPException."""
        data = {"sub": "123"}
        # Create already expired token
        token = JWTHandler.create_access_token(
            data=data,
            expires_delta=timedelta(seconds=-1)
        )

        with pytest.raises(HTTPException) as exc_info:
            JWTHandler.decode_token(token)

        assert exc_info.value.status_code == 401

    def test_verify_token_type_access(self):
        """Test verifying access token type."""
        token = JWTHandler.create_access_token(data={"sub": "123"})
        payload = JWTHandler.decode_token(token)

        # Should not raise
        JWTHandler.verify_token_type(payload, "access")

    def test_verify_token_type_refresh(self):
        """Test verifying refresh token type."""
        token = JWTHandler.create_refresh_token(data={"sub": "123"})
        payload = JWTHandler.decode_token(token)

        # Should not raise
        JWTHandler.verify_token_type(payload, "refresh")

    def test_verify_wrong_token_type(self):
        """Test verifying wrong token type raises HTTPException."""
        token = JWTHandler.create_access_token(data={"sub": "123"})
        payload = JWTHandler.decode_token(token)

        with pytest.raises(HTTPException) as exc_info:
            JWTHandler.verify_token_type(payload, "refresh")

        assert exc_info.value.status_code == 401
        assert "Invalid token type" in exc_info.value.detail

    def test_token_contains_all_data(self):
        """Test that token preserves all data fields."""
        data = {
            "sub": "123",
            "username": "testuser",
            "role": "admin",
            "email": "test@example.com",
            "custom_field": "custom_value"
        }

        token = JWTHandler.create_access_token(data=data)
        payload = JWTHandler.decode_token(token)

        for key, value in data.items():
            assert payload[key] == value
