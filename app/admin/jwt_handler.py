"""
JWT token validation for Admin Panel.
Uses the same secret key as Web API for token verification.
"""
import logging
from typing import Dict, Any
from jose import JWTError, jwt
from fastapi import HTTPException, status

from config import settings

logger = logging.getLogger(__name__)


class JWTHandler:
    """Handler for JWT token operations (validation only)"""

    @staticmethod
    def decode_token(token: str) -> Dict[str, Any]:
        """
        Decode and validate JWT token.

        Args:
            token: JWT token string to decode

        Returns:
            Decoded token payload

        Raises:
            HTTPException: If token is invalid or expired
        """
        try:
            payload = jwt.decode(
                token,
                settings.jwt_secret_key,
                algorithms=[settings.jwt_algorithm]
            )
            return payload
        except JWTError as e:
            logger.warning(f"JWT decode error: {e}")
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or expired token",
                headers={"WWW-Authenticate": "Bearer"},
            )

    @staticmethod
    def verify_token_type(payload: Dict[str, Any], expected_type: str = "access") -> bool:
        """
        Verify that token is of the expected type.

        Args:
            payload: Decoded token payload
            expected_type: Expected token type ("access" or "refresh")

        Returns:
            True if token type matches

        Raises:
            HTTPException: If token type doesn't match
        """
        token_type = payload.get("type")
        if token_type != expected_type:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=f"Invalid token type. Expected {expected_type}, got {token_type}",
                headers={"WWW-Authenticate": "Bearer"},
            )
        return True

    @staticmethod
    def get_user_data_from_token(token: str) -> Dict[str, Any]:
        """
        Extract user data from token.

        Args:
            token: JWT token string

        Returns:
            User data dict with id, username, email, role

        Raises:
            HTTPException: If token is invalid
        """
        payload = JWTHandler.decode_token(token)
        JWTHandler.verify_token_type(payload, "access")

        user_id = payload.get("sub")
        if user_id is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Could not validate credentials",
                headers={"WWW-Authenticate": "Bearer"},
            )

        # Extract user data from token payload
        user_data = {
            "id": int(user_id),
            "username": payload.get("username"),
            "email": payload.get("email"),
            "role": payload.get("role"),
            "is_active": payload.get("is_active", True),
        }

        logger.info(f"User authenticated from JWT: {user_data.get('username')} (role={user_data.get('role')})")
        return user_data
