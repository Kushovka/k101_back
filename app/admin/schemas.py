"""
Admin Panel schemas for user management.
Pydantic models for request/response validation.
"""
from pydantic import BaseModel, Field, field_validator, EmailStr
from typing import Optional, List
from datetime import datetime
from decimal import Decimal


class AdminUserListItem(BaseModel):
    """
    Brief user information for list view.
    Contains essential fields for user management overview.
    """
    id: int = Field(..., description="User ID")
    username: str = Field(..., description="Username")
    email: Optional[str] = Field(None, description="Email address")
    first_name: Optional[str] = Field(None, description="First name")
    last_name: Optional[str] = Field(None, description="Last name")
    is_blocked: bool = Field(..., description="Account blocked status")
    role: str = Field(..., description="User role (user, moderator, admin)")
    registration_date: datetime = Field(..., description="Registration timestamp")
    last_login: Optional[datetime] = Field(None, description="Last login timestamp")
    telegram_username: Optional[str] = Field(None, description="Linked Telegram username")

    class Config:
        from_attributes = True
        json_schema_extra = {
            "example": {
                "id": 1,
                "username": "ivan_petrov",
                "email": "ivan@example.com",
                "first_name": "Иван",
                "last_name": "Петров",
                "is_blocked": False,
                "role": "user",
                "registration_date": "2025-01-15T10:30:00",
                "last_login": "2025-01-20T14:30:00",
                "telegram_username": "ivan_tg"
            }
        }


class AdminUserListResponse(BaseModel):
    """
    Paginated response for user list.
    Implements cursor-based pagination for efficiency.
    """
    total: int = Field(..., description="Total number of users")
    users: List[AdminUserListItem] = Field(..., description="List of users")
    page: int = Field(..., description="Current page number")
    page_size: int = Field(..., description="Items per page")
    total_pages: int = Field(..., description="Total number of pages")

    class Config:
        json_schema_extra = {
            "example": {
                "total": 100,
                "users": [],
                "page": 1,
                "page_size": 20,
                "total_pages": 5
            }
        }


class AdminUserDetailResponse(BaseModel):
    """
    Detailed user information with statistics.
    Used for individual user view/edit page.
    """
    # Basic info
    id: int = Field(..., description="User ID")
    username: str = Field(..., description="Username")
    email: Optional[str] = Field(None, description="Email address")
    first_name: Optional[str] = Field(None, description="First name")
    last_name: Optional[str] = Field(None, description="Last name")
    telegram_username: Optional[str] = Field(None, description="Linked Telegram username")

    # Status and role
    role: str = Field(..., description="User role")
    is_blocked: bool = Field(..., description="Account blocked status")

    # Financial
    balance: Decimal = Field(..., description="Account balance in RUB")
    free_requests_count: int = Field(..., description="Free requests remaining")

    # Timestamps
    registration_date: datetime = Field(..., description="Registration date")
    last_login: Optional[datetime] = Field(None, description="Last login date")

    # Statistics
    total_requests: int = Field(..., description="Total requests made")
    total_spent: Decimal = Field(..., description="Total amount spent")

    # Top requests (for future implementation)
    recent_requests: List[dict] = Field(default_factory=list, description="Recent search requests")

    class Config:
        from_attributes = True
        json_schema_extra = {
            "example": {
                "id": 1,
                "username": "ivan_petrov",
                "email": "ivan@example.com",
                "first_name": "Иван",
                "last_name": "Петров",
                "telegram_username": "ivan_tg",
                "role": "user",
                "is_blocked": False,
                "balance": "100.50",
                "free_requests_count": 3,
                "registration_date": "2025-01-15T10:30:00",
                "last_login": "2025-01-20T14:30:00",
                "total_requests": 25,
                "total_spent": "300.00",
                "recent_requests": []
            }
        }


class UpdateUserRequest(BaseModel):
    """
    Request schema for updating user information.
    All fields are optional - only provided fields will be updated.
    """
    email: Optional[EmailStr] = Field(None, description="New email address")
    first_name: Optional[str] = Field(None, max_length=100, description="New first name")
    last_name: Optional[str] = Field(None, max_length=100, description="New last name")

    @field_validator("first_name", "last_name")
    @classmethod
    def validate_name_fields(cls, v: Optional[str]) -> Optional[str]:
        """Validate name fields - trim whitespace, check length"""
        if v is not None:
            v = v.strip()
            if len(v) == 0:
                return None
            if len(v) > 100:
                raise ValueError("Name too long (max 100 characters)")
        return v

    class Config:
        json_schema_extra = {
            "example": {
                "email": "newemail@example.com",
                "first_name": "Иван",
                "last_name": "Иванов"
            }
        }


class ToggleUserActiveRequest(BaseModel):
    """
    Request schema for toggling user active/blocked status.
    """
    is_blocked: bool = Field(..., description="Set user blocked status (True = blocked, False = active)")

    class Config:
        json_schema_extra = {
            "example": {
                "is_blocked": False
            }
        }


class ToggleUserActiveResponse(BaseModel):
    """
    Response schema for toggle active operation.
    """
    success: bool = Field(..., description="Operation success status")
    user_id: int = Field(..., description="User ID")
    is_blocked: bool = Field(..., description="New blocked status")
    message: str = Field(..., description="Result message")

    class Config:
        json_schema_extra = {
            "example": {
                "success": True,
                "user_id": 1,
                "is_blocked": False,
                "message": "User activated successfully"
            }
        }


class DeleteUserResponse(BaseModel):
    """
    Response schema for user deletion.
    """
    success: bool = Field(..., description="Operation success status")
    user_id: int = Field(..., description="Deleted user ID")
    message: str = Field(..., description="Result message")

    class Config:
        json_schema_extra = {
            "example": {
                "success": True,
                "user_id": 1,
                "message": "User deleted successfully"
            }
        }


class CreateUserRequest(BaseModel):
    """
    Request schema for creating a new user by admin.
    """
    username: str = Field(..., min_length=3, max_length=30, description="Username (3-30 characters)")
    email: EmailStr = Field(..., description="Email address")
    first_name: Optional[str] = Field(None, max_length=100, description="First name")
    last_name: Optional[str] = Field(None, max_length=100, description="Last name")
    role: Optional[str] = Field(default="user", description="User role (user, moderator, admin)")

    @field_validator("username")
    @classmethod
    def validate_username(cls, v: str) -> str:
        """Validate username - alphanumeric with - and _"""
        import re
        v = v.strip()
        if not re.match(r'^[a-zA-Z0-9_-]{3,30}$', v):
            raise ValueError("Username must contain only letters, numbers, - and _")
        return v

    @field_validator("role")
    @classmethod
    def validate_role(cls, v: Optional[str]) -> str:
        """Validate role"""
        if v not in ["user", "moderator", "admin"]:
            raise ValueError("Role must be one of: user, moderator, admin")
        return v

    class Config:
        json_schema_extra = {
            "example": {
                "username": "ivan_petrov",
                "email": "ivan@example.com",
                "first_name": "Иван",
                "last_name": "Петров",
                "role": "user"
            }
        }


class CreateUserResponse(BaseModel):
    """
    Response schema for user creation.
    """
    success: bool = Field(..., description="Operation success status")
    user_id: int = Field(..., description="Created user ID")
    username: str = Field(..., description="Username")
    email: str = Field(..., description="Email address")
    role: str = Field(..., description="User role")
    temporary_password: str = Field(..., description="Temporary password for first login")
    message: str = Field(..., description="Result message")

    class Config:
        json_schema_extra = {
            "example": {
                "success": True,
                "user_id": 123,
                "username": "ivan_petrov",
                "email": "ivan@example.com",
                "role": "user",
                "temporary_password": "Temp12345",
                "message": "User created successfully. Temporary password has been generated."
            }
        }


# ===== Telegram Registration Request Schemas =====

class RegistrationRequestItem(BaseModel):
    """Registration request item for list view"""
    id: int
    telegram_id: int
    telegram_username: Optional[str] = None
    status: str
    created_at: datetime
    reviewed_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class RegistrationRequestsListResponse(BaseModel):
    """Paginated registration requests list"""
    total: int
    requests: List[RegistrationRequestItem]
    page: int
    page_size: int
    total_pages: int


class RejectRegistrationRequest(BaseModel):
    """Request body for rejecting registration"""
    reason: Optional[str] = Field(None, max_length=500, description="Rejection reason")


class ApproveRegistrationResponse(BaseModel):
    """Response after approving registration"""
    success: bool
    user_id: int
    telegram_id: int
    username: str
    message: str


class RejectRegistrationResponse(BaseModel):
    """Response after rejecting registration"""
    success: bool
    telegram_id: int
    reason: Optional[str] = None
    message: str


# ===== Pricing Configuration Schemas =====

class PricingConfigResponse(BaseModel):
    """Current pricing configuration"""
    id: int
    search_cost_name: Decimal = Field(..., description="Cost for search by name (RUB)")
    search_cost_phone: Decimal = Field(..., description="Cost for search by phone (RUB)")
    search_cost_email: Decimal = Field(..., description="Cost for search by email (RUB)")
    search_cost_dossier: Decimal = Field(..., description="Cost for AI dossier generation (RUB)")
    new_user_free_requests: int = Field(..., description="Free requests for new users")
    new_user_initial_balance: Decimal = Field(..., description="Initial balance for new users (RUB)")
    updated_at: datetime
    updated_by_admin_id: Optional[int] = None

    class Config:
        from_attributes = True
        json_schema_extra = {
            "example": {
                "id": 1,
                "search_cost_name": 15.00,
                "search_cost_phone": 10.00,
                "search_cost_email": 10.00,
                "search_cost_dossier": 15.00,
                "new_user_free_requests": 5,
                "new_user_initial_balance": 0.00,
                "updated_at": "2026-01-07T12:00:00",
                "updated_by_admin_id": 1
            }
        }


class UpdatePricingRequest(BaseModel):
    """Request to update pricing configuration"""
    search_cost_name: Optional[Decimal] = Field(None, gt=0, description="Cost for search by name (RUB)")
    search_cost_phone: Optional[Decimal] = Field(None, gt=0, description="Cost for search by phone (RUB)")
    search_cost_email: Optional[Decimal] = Field(None, gt=0, description="Cost for search by email (RUB)")
    search_cost_dossier: Optional[Decimal] = Field(None, gt=0, description="Cost for AI dossier generation (RUB)")
    new_user_free_requests: Optional[int] = Field(None, ge=0, description="Free requests for new users")
    new_user_initial_balance: Optional[Decimal] = Field(None, ge=0, description="Initial balance for new users (RUB)")

    class Config:
        json_schema_extra = {
            "example": {
                "search_cost_name": 20.00,
                "search_cost_phone": 12.00,
                "search_cost_email": 12.00,
                "search_cost_dossier": 20.00,
                "new_user_free_requests": 3,
                "new_user_initial_balance": 0.00
            }
        }


class UpdatePricingResponse(BaseModel):
    """Response after updating pricing"""
    success: bool
    pricing: PricingConfigResponse
    message: str

    class Config:
        json_schema_extra = {
            "example": {
                "success": True,
                "pricing": {
                    "id": 1,
                    "search_cost_name": 20.00,
                    "search_cost_phone": 12.00,
                    "search_cost_email": 12.00,
                    "search_cost_dossier": 20.00,
                    "new_user_free_requests": 3,
                    "new_user_initial_balance": 0.00,
                    "updated_at": "2026-01-07T12:00:00",
                    "updated_by_admin_id": 1
                },
                "message": "Pricing updated successfully"
            }
        }


# ===== System Statistics Schemas =====

class UserStats(BaseModel):
    """User statistics"""
    total: int = Field(..., description="Total number of users")
    active: int = Field(..., description="Active users (not blocked)")
    blocked: int = Field(..., description="Blocked users")
    new_last_24h: int = Field(..., description="New users in last 24 hours")
    new_last_7d: int = Field(..., description="New users in last 7 days")
    new_last_30d: int = Field(..., description="New users in last 30 days")

    class Config:
        json_schema_extra = {
            "example": {
                "total": 150,
                "active": 140,
                "blocked": 10,
                "new_last_24h": 5,
                "new_last_7d": 25,
                "new_last_30d": 80
            }
        }


class RequestStats(BaseModel):
    """Request statistics"""
    total: int = Field(..., description="Total requests")
    successful: int = Field(..., description="Successful requests")
    failed: int = Field(..., description="Failed requests")
    last_24h: int = Field(..., description="Requests in last 24 hours")
    last_7d: int = Field(..., description="Requests in last 7 days")
    last_30d: int = Field(..., description="Requests in last 30 days")
    by_type: dict = Field(..., description="Requests grouped by type")

    class Config:
        json_schema_extra = {
            "example": {
                "total": 1500,
                "successful": 1450,
                "failed": 50,
                "last_24h": 100,
                "last_7d": 500,
                "last_30d": 1200,
                "by_type": {
                    "search_name": 500,
                    "search_phone": 600,
                    "search_email": 300,
                    "dossier": 100
                }
            }
        }


class PaymentStats(BaseModel):
    """Payment statistics"""
    total_payments: int = Field(..., description="Total number of payments")
    total_amount: Decimal = Field(..., description="Total payment amount (RUB)")
    by_status: dict = Field(..., description="Payments grouped by status")
    completed_amount: Decimal = Field(..., description="Total completed payment amount (RUB)")

    class Config:
        json_schema_extra = {
            "example": {
                "total_payments": 200,
                "total_amount": "50000.00",
                "by_status": {
                    "completed": 180,
                    "pending": 10,
                    "failed": 10
                },
                "completed_amount": "48000.00"
            }
        }


class FinancialStats(BaseModel):
    """Financial statistics"""
    total_user_balance: Decimal = Field(..., description="Total balance of all users (RUB)")
    average_user_balance: int = Field(..., description="Average user balance (RUB)")
    total_spent: Decimal = Field(..., description="Total amount spent by all users (RUB)")
    payments: PaymentStats = Field(..., description="Payment statistics")

    class Config:
        json_schema_extra = {
            "example": {
                "total_user_balance": "15000.00",
                "average_user_balance": 100,
                "total_spent": "75000.00",
                "payments": {
                    "total_payments": 200,
                    "total_amount": "50000.00",
                    "by_status": {
                        "completed": 180,
                        "pending": 10,
                        "failed": 10
                    },
                    "completed_amount": "48000.00"
                }
            }
        }


class RegistrationStats(BaseModel):
    """Registration request statistics"""
    total: int = Field(..., description="Total registration requests")
    pending: int = Field(..., description="Pending approval")
    approved: int = Field(..., description="Approved requests")
    rejected: int = Field(..., description="Rejected requests")

    class Config:
        json_schema_extra = {
            "example": {
                "total": 50,
                "pending": 5,
                "approved": 40,
                "rejected": 5
            }
        }


class FileProcessingStats(BaseModel):
    """File processing statistics"""
    total_files_uploaded: int = Field(..., description="Total files uploaded to system")
    total_records_parsed: int = Field(..., description="Total records across all OpenSearch indices")
    files_processing: int = Field(..., description="Files currently being processed")
    files_completed: int = Field(..., description="Successfully processed files")
    files_failed: int = Field(..., description="Failed files")
    total_raw_files_size_bytes: int = Field(0, description="Total size of raw files in bytes")
    total_raw_files_size_gb: float = Field(0.0, description="Total size of raw files in GB")

    class Config:
        json_schema_extra = {
            "example": {
                "total_files_uploaded": 250,
                "total_records_parsed": 1500000,
                "files_processing": 5,
                "files_completed": 230,
                "files_failed": 15,
                "total_raw_files_size_bytes": 2684354560,
                "total_raw_files_size_mb": 2560.0,
                "total_raw_files_size_gb": 2.5
            }
        }


class OpenSearchStats(BaseModel):
    """OpenSearch cluster statistics"""
    size_bytes: int = Field(0, description="Total indices size in bytes")
    size_human: str = Field("0 B", description="Total indices size (human-readable)")
    size_gb: float = Field(0.0, description="Total indices size in GB")

    class Config:
        json_schema_extra = {
            "example": {
                "size_bytes": 2254857830,
                "size_human": "2.1 GB",
                "size_mb": 2150.8,
                "size_gb": 2.1
            }
        }


# ===== Admin Balance Top-Up Schemas =====

class AdminTopUpRequest(BaseModel):
    """
    Request schema for admin balance top-up.
    Admin can add balance to any user without payment.
    """
    amount: Decimal = Field(..., gt=0, description="Amount to add to user balance (RUB)")
    reason: Optional[str] = Field(None, max_length=500, description="Reason for top-up (optional)")

    class Config:
        json_schema_extra = {
            "example": {
                "amount": 100.00,
                "reason": "Bonus for testing"
            }
        }


class AdminTopUpResponse(BaseModel):
    """
    Response schema for admin balance top-up.
    """
    success: bool = Field(..., description="Operation success status")
    user_id: int = Field(..., description="User ID")
    username: str = Field(..., description="Username")
    previous_balance: Decimal = Field(..., description="Balance before top-up")
    amount_added: Decimal = Field(..., description="Amount added")
    new_balance: Decimal = Field(..., description="Balance after top-up")
    reason: Optional[str] = Field(None, description="Top-up reason")
    message: str = Field(..., description="Result message")

    class Config:
        json_schema_extra = {
            "example": {
                "success": True,
                "user_id": 1,
                "username": "ivan_petrov",
                "previous_balance": "50.00",
                "amount_added": "100.00",
                "new_balance": "150.00",
                "reason": "Bonus for testing",
                "message": "Successfully added 100.00 RUB to user ivan_petrov"
            }
        }


class SystemStatsResponse(BaseModel):
    """Complete system statistics response"""
    users: UserStats = Field(..., description="User statistics")
    requests: RequestStats = Field(..., description="Request statistics")
    financial: FinancialStats = Field(..., description="Financial statistics")
    registration_requests: RegistrationStats = Field(..., description="Registration request statistics")
    files: FileProcessingStats = Field(..., description="File processing statistics")
    opensearch: OpenSearchStats = Field(..., description="OpenSearch cluster statistics")
    gateway_status: str = Field(..., description="Gateway health status")

    class Config:
        json_schema_extra = {
            "example": {
                "users": {
                    "total": 150,
                    "active": 140,
                    "blocked": 10,
                    "new_last_24h": 5,
                    "new_last_7d": 25,
                    "new_last_30d": 80
                },
                "requests": {
                    "total": 1500,
                    "successful": 1450,
                    "failed": 50,
                    "last_24h": 100,
                    "last_7d": 500,
                    "last_30d": 1200,
                    "by_type": {
                        "search_name": 500,
                        "search_phone": 600,
                        "search_email": 300,
                        "dossier": 100
                    }
                },
                "financial": {
                    "total_user_balance": "15000.00",
                    "average_user_balance": 100,
                    "total_spent": "75000.00",
                    "payments": {
                        "total_payments": 200,
                        "total_amount": "50000.00",
                        "by_status": {
                            "completed": 180,
                            "pending": 10,
                            "failed": 10
                        },
                        "completed_amount": "48000.00"
                    }
                },
                "registration_requests": {
                    "total": 50,
                    "pending": 5,
                    "approved": 40,
                    "rejected": 5
                },
                "files": {
                    "total_files_uploaded": 250,
                    "total_records_parsed": 1500000,
                    "files_processing": 5,
                    "files_completed": 230,
                    "files_failed": 15
                },
                "opensearch": {
                    "size_bytes": 2254857830,
                    "size_human": "2.1 GB"
                },
                "gateway_status": "healthy"
            }
        }


# ===== User Search History Schemas =====

class AdminUserRequestItem(BaseModel):
    """Single search request entry for admin user history view."""
    id: int = Field(..., description="Request ID")
    request_type: str = Field(..., description="Request type (search_name, search_phone, search_email, dossier)")
    request_cost: Decimal = Field(..., description="Cost of the request (RUB)")
    status: str = Field(..., description="Status (success, insufficient_funds, failed)")
    search_query: Optional[str] = Field(None, description="Search query string")
    results_count: Optional[int] = Field(None, description="Number of results returned")
    request_date: datetime = Field(..., description="Request timestamp")

    class Config:
        from_attributes = True
        json_schema_extra = {
            "example": {
                "id": 42,
                "request_type": "search_name",
                "request_cost": "15.00",
                "status": "success",
                "search_query": "Иван Петров",
                "results_count": 3,
                "request_date": "2025-01-20T14:30:00"
            }
        }


class AdminUserRequestsResponse(BaseModel):
    """Paginated response for user search history."""
    total: int = Field(..., description="Total number of requests")
    requests: List[AdminUserRequestItem] = Field(..., description="List of requests")
    page: int = Field(..., description="Current page number")
    page_size: int = Field(..., description="Items per page")
    total_pages: int = Field(..., description="Total number of pages")
