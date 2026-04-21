"""
Password hashing and verification utilities.
Uses bcrypt for secure password hashing.
"""
import logging
import secrets
import string
from passlib.context import CryptContext

logger = logging.getLogger(__name__)

# Create password context with bcrypt
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


class PasswordHandler:
    """Handler for password hashing and verification"""

    @staticmethod
    def hash_password(password: str) -> str:
        """
        Hash a password using bcrypt.

        Args:
            password: Plain text password to hash

        Returns:
            Hashed password string
        """
        return pwd_context.hash(password)

    @staticmethod
    def verify_password(plain_password: str, hashed_password: str) -> bool:
        """
        Verify a password against its hash.

        Args:
            plain_password: Plain text password to verify
            hashed_password: Hashed password to check against

        Returns:
            True if password matches, False otherwise
        """
        try:
            return pwd_context.verify(plain_password, hashed_password)
        except Exception as e:
            logger.error(f"Error verifying password: {e}")
            return False

    @staticmethod
    def generate_temporary_password(length: int = 12) -> str:
        """
        Generate a secure random temporary password.

        Args:
            length: Length of password (default: 12)

        Returns:
            Random password containing letters, digits, and special characters
        """
        # Define character sets
        letters = string.ascii_letters
        digits = string.digits
        special = "!@#$%&*"
        all_characters = letters + digits + special

        # Ensure password contains at least one of each character type
        password = [
            secrets.choice(string.ascii_lowercase),
            secrets.choice(string.ascii_uppercase),
            secrets.choice(digits),
            secrets.choice(special),
        ]

        # Fill the rest with random characters
        password += [secrets.choice(all_characters) for _ in range(length - 4)]

        # Shuffle to avoid predictable pattern
        secrets.SystemRandom().shuffle(password)

        return ''.join(password)
