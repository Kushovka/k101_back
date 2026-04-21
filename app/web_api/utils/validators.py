"""
Input validation utilities for web API.
Validates emails, phones, names, and other user inputs.
"""
import re
import logging
from typing import Tuple
import phonenumbers
from phonenumbers import NumberParseException

logger = logging.getLogger(__name__)

# Regex patterns
EMAIL_PATTERN = re.compile(r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$')
SHA1_PATTERN = re.compile(r'^[a-f0-9]{40}$')
USERNAME_PATTERN = re.compile(r'^[a-zA-Z0-9_-]{3,30}$')


class InputValidator:
    """Validator for user input"""

    @staticmethod
    def validate_email(email: str) -> Tuple[bool, str]:
        """
        Validate email format.

        Args:
            email: Email string to validate

        Returns:
            Tuple of (is_valid, error_message)
        """
        if not email or not isinstance(email, str):
            return False, "Email is required"

        email = email.strip()

        if len(email) > 254:
            return False, "Email is too long (max 254 characters)"

        if not EMAIL_PATTERN.match(email):
            return False, "Invalid email format"

        return True, ""

    @staticmethod
    def validate_phone(phone: str) -> Tuple[bool, str]:
        """
        Validate phone number format.
        Supports Russian, Kazakh, Belarusian, Ukrainian numbers.

        Args:
            phone: Phone string to validate

        Returns:
            Tuple of (is_valid, error_message)
        """
        if not phone or not isinstance(phone, str):
            return False, "Phone number is required"

        phone = phone.strip()

        # Security check: prevent injection
        if not re.match(r'^[\d\s\-\+\(\)]+$', phone):
            return False, "Phone number contains invalid characters"

        if len(phone) > 20:
            return False, "Phone number is too long"

        # Try to parse with phonenumbers library
        try:
            # Remove spaces and dashes
            clean_phone = re.sub(r'[\s\-\(\)]', '', phone)

            # Try parsing with different regions
            for region in ['RU', 'KZ', 'BY', 'UA']:
                try:
                    parsed = phonenumbers.parse(clean_phone, region)
                    if phonenumbers.is_valid_number(parsed):
                        return True, ""
                except NumberParseException:
                    continue

            return False, "Invalid phone number format"

        except Exception as e:
            logger.error(f"Phone validation error: {e}")
            return False, "Phone number validation failed"

    @staticmethod
    def validate_name(name: str) -> Tuple[bool, str]:
        """
        Validate person name.

        Args:
            name: Name string to validate

        Returns:
            Tuple of (is_valid, error_message)
        """
        if not name or not isinstance(name, str):
            return False, "Name is required"

        name = name.strip()

        if len(name) < 2:
            return False, "Name is too short (min 2 characters)"

        if len(name) > 200:
            return False, "Name is too long (max 200 characters)"

        # Allow letters, spaces, hyphens, apostrophes
        if not re.match(r'^[a-zA-Zа-яА-ЯёЁ\s\-\'\.]+$', name):
            return False, "Name contains invalid characters"

        return True, ""

    @staticmethod
    def validate_username(username: str) -> Tuple[bool, str]:
        """
        Validate username format.

        Args:
            username: Username string to validate

        Returns:
            Tuple of (is_valid, error_message)
        """
        if not username or not isinstance(username, str):
            return False, "Username is required"

        username = username.strip()

        if not USERNAME_PATTERN.match(username):
            return False, "Username must be 3-30 characters long and contain only letters, numbers, underscores, and hyphens"

        return True, ""

    @staticmethod
    def validate_password(password: str) -> Tuple[bool, str]:
        """
        Validate password strength.

        Args:
            password: Password string to validate

        Returns:
            Tuple of (is_valid, error_message)
        """
        if not password or not isinstance(password, str):
            return False, "Password is required"

        if len(password) < 8:
            return False, "Password must be at least 8 characters long"

        if len(password) > 128:
            return False, "Password is too long (max 128 characters)"

        # Check for at least one digit, one letter
        if not re.search(r'[0-9]', password):
            return False, "Password must contain at least one digit"

        if not re.search(r'[a-zA-Z]', password):
            return False, "Password must contain at least one letter"

        return True, ""

    @staticmethod
    def validate_snils(snils: str) -> Tuple[bool, str]:
        """
        Validate SNILS format (11 digits).

        Args:
            snils: SNILS string to validate

        Returns:
            Tuple of (is_valid, error_message)
        """
        if not snils or not isinstance(snils, str):
            return False, "SNILS is required"

        digits = re.sub(r'\D', '', snils.strip())

        if len(digits) != 11:
            return False, "SNILS must contain exactly 11 digits"

        return True, ""

    @staticmethod
    def validate_ipn(ipn: str) -> Tuple[bool, str]:
        """
        Validate INN format (10 or 12 digits).

        Args:
            ipn: INN string to validate

        Returns:
            Tuple of (is_valid, error_message)
        """
        if not ipn or not isinstance(ipn, str):
            return False, "INN is required"

        digits = re.sub(r'\D', '', ipn.strip())

        if len(digits) not in (10, 12):
            return False, "INN must contain 10 or 12 digits"

        return True, ""

    @staticmethod
    def validate_person_id(person_id: str) -> Tuple[bool, str]:
        """
        Validate person_id format (SHA1 hash).

        Args:
            person_id: Person ID string to validate

        Returns:
            Tuple of (is_valid, error_message)
        """
        if not person_id or not isinstance(person_id, str):
            return False, "Person ID is required"

        person_id = person_id.strip()

        if not SHA1_PATTERN.match(person_id):
            return False, "Invalid person ID format (must be SHA1 hash)"

        return True, ""

    @staticmethod
    def validate_vin(vin: str) -> Tuple[bool, str]:
        """
        Validate VIN (Vehicle Identification Number) format.

        Args:
            vin: VIN string to validate

        Returns:
            Tuple of (is_valid, error_message)
        """
        if not vin or not isinstance(vin, str):
            return False, "VIN is required"

        cleaned = re.sub(r'\s', '', vin.strip()).upper()

        if len(cleaned) != 17:
            return False, "VIN must be exactly 17 characters"

        if not re.match(r'^[A-HJ-NPR-Z0-9]{17}$', cleaned):
            return False, "VIN contains invalid characters (I, O, Q are not allowed)"

        return True, ""

    @staticmethod
    def validate_license_plate(plate: str) -> Tuple[bool, str]:
        """
        Validate CIS vehicle registration plate (RU/UA/KZ/BY/AM/AZ/MD/UZ/KG formats).

        Args:
            plate: License plate string to validate

        Returns:
            Tuple of (is_valid, error_message)
        """
        if not plate or not isinstance(plate, str):
            return False, "License plate is required"

        cleaned = re.sub(r'[\s\-]', '', plate.strip()).upper()

        _cis = re.compile(
            r'^(?:'
            r'[А-ЯA-Z]\d{3}[А-ЯA-Z]{2}\d{2,3}'  # RU/KG: А000АА77
            r'|[А-ЯA-Z]{2}\d{4}[А-ЯA-Z]{2}'       # UA: АА0000АА
            r'|\d{3}[A-Z]{2,3}\d{2}'               # KZ: 777ABC02
            r'|\d{4}[А-ЯA-Z]{2}\d'                 # BY: 1234АА7
            r'|\d{2}[А-ЯA-Z]{2}\d{3}'             # AM: 00АА000
            r'|[А-ЯA-Z]{2}\d{3}[А-ЯA-Z]{2}'       # MD: АА000АА
            r'|\d{2}[A-Z]{2}\d{3}'                 # AZ: 10AA000
            r'|\d{2}[A-Z]\d{3}[A-Z]{2}'            # UZ: 01A123AA
            r')$'
        )
        if not _cis.match(cleaned):
            return False, "Invalid license plate format. Supported: RU (А000АА77), UA (АА0000АА), KZ (777ABC02), BY (1234АА7), AM (00АА000), AZ (10AA000), MD (АА000АА), UZ (01A123AA)"

        return True, ""
