"""
User schemas for request and response validation.
"""
from pydantic import BaseModel, Field, field_validator
from typing import Optional, Any, Dict
from datetime import datetime
from decimal import Decimal
from enum import Enum


class RequestStatus(str, Enum):
    """
    Request status enum for user search history.

    Statuses:
    - success: Request completed successfully
    - insufficient_funds: User doesn't have enough balance for the operation
    - failed: Request failed due to system error (reserved for future use, not currently used in code)
    """
    SUCCESS = "success"
    INSUFFICIENT_FUNDS = "insufficient_funds"
    FAILED = "failed"


class UserProfile(BaseModel):
    """User profile response"""
    id: int = Field(..., description="User ID")
    username: str = Field(..., description="Username")
    email: Optional[str] = Field(default=None, description="Email address")
    first_name: Optional[str] = Field(default=None, description="First name")
    last_name: Optional[str] = Field(default=None, description="Last name")
    role: str = Field(..., description="User role (user, moderator, admin)")
    balance: Decimal = Field(..., description="Account balance in RUB")
    free_requests_count: int = Field(..., description="Number of free requests remaining")
    registration_date: datetime = Field(..., description="Registration date")
    is_blocked: bool = Field(..., description="Whether user is blocked")

    class Config:
        from_attributes = True
        json_schema_extra = {
            "example": {
                "id": 1,
                "username": "ivan_petrov",
                "email": "ivan@example.com",
                "first_name": "Иван",
                "last_name": "Петров",
                "role": "user",
                "balance": "100.50",
                "free_requests_count": 3,
                "registration_date": "2025-01-15T10:30:00",
                "is_blocked": False
            }
        }


class UpdateProfileRequest(BaseModel):
    """Update user profile request"""
    email: Optional[str] = Field(default=None, description="New email address")
    first_name: Optional[str] = Field(default=None, description="New first name")
    last_name: Optional[str] = Field(default=None, description="New last name")

    class Config:
        json_schema_extra = {
            "example": {
                "email": "newemail@example.com",
                "first_name": "Иван",
                "last_name": "Петров"
            }
        }


class DepositRequest(BaseModel):
    """Balance deposit request"""
    amount: Decimal = Field(..., gt=0, description="Amount to deposit in RUB (must be positive)")

    @field_validator("amount")
    @classmethod
    def validate_amount(cls, v: Decimal) -> Decimal:
        if v <= 0:
            raise ValueError("Amount must be positive")
        if v > Decimal("1000000"):
            raise ValueError("Amount is too large (max 1,000,000 RUB)")
        # Round to 2 decimal places
        return round(v, 2)

    class Config:
        json_schema_extra = {
            "example": {
                "amount": "100.00"
            }
        }


class DepositResponse(BaseModel):
    """Balance deposit response"""
    success: bool = Field(..., description="Whether deposit was successful")
    amount: float = Field(..., description="Amount deposited")
    new_balance: float = Field(..., description="New account balance")
    message: str = Field(..., description="Success message")

    class Config:
        json_schema_extra = {
            "example": {
                "success": True,
                "amount": 100.00,
                "new_balance": 200.50,
                "message": "Balance successfully updated"
            }
        }


class UserRequest(BaseModel):
    """User request history item (list view)"""
    id: int = Field(..., description="Request ID")
    request_type: str = Field(..., description="Type of request (search_name, search_phone, etc.)")
    request_cost: Decimal = Field(..., description="Cost of the request")
    status: str = Field(
        ...,
        description=(
            "Request status:\n"
            "- success: Request completed successfully\n"
            "- insufficient_funds: User doesn't have enough balance\n"
            "- failed: Request failed due to system error (reserved for future use)"
        )
    )
    request_date: datetime = Field(..., description="Request date")
    search_query: Optional[str] = Field(default=None, description="Search query entered by the user")
    results_count: Optional[int] = Field(default=None, description="Number of results found")

    class Config:
        from_attributes = True
        json_schema_extra = {
            "examples": [
                {
                    "id": 1,
                    "request_type": "search_name",
                    "request_cost": "15.00",
                    "status": "success",
                    "request_date": "2025-01-15T10:30:00",
                    "search_query": "Иванов Иван",
                    "results_count": 3
                },
                {
                    "id": 2,
                    "request_type": "search_phone",
                    "request_cost": "10.00",
                    "status": "insufficient_funds",
                    "request_date": "2025-01-15T11:00:00",
                    "search_query": "+79001234567",
                    "results_count": 0
                }
            ]
        }


class UserRequestDetail(BaseModel):
    """Full details of a single user request, including result snapshot"""
    id: int = Field(..., description="Request ID")
    request_type: str = Field(..., description="Type of request (search_name, search_phone, etc.)")
    request_cost: Decimal = Field(..., description="Cost of the request")
    status: str = Field(..., description="Request status: success / insufficient_funds / failed")
    request_date: datetime = Field(..., description="Request date and time")
    search_query: Optional[str] = Field(default=None, description="Search query entered by the user")
    results_count: Optional[int] = Field(default=None, description="Number of results found")
    has_results: bool = Field(..., description="Whether this request returned any results")
    result_snapshot: Optional[Dict[str, Any]] = Field(
        default=None,
        description="Full result snapshot returned to the user at the time of the request"
    )

    class Config:
        from_attributes = True
        json_schema_extra = {
            "example": {
                "id": 42,
                "request_type": "search_name",
                "request_cost": "15.00",
                "status": "success",
                "request_date": "2025-01-15T10:30:00",
                "search_query": "Иванов Иван",
                "results_count": 2,
                "has_results": True,
                "result_snapshot": {
                    "total": 2,
                    "results": [],
                    "page": 1,
                    "page_size": 10,
                    "total_pages": 1,
                    "cost": 15.0,
                    "message": "Search completed successfully"
                }
            }
        }


class SnapshotListItem(BaseModel):
    """One item in the snapshots list — minimal metadata for display in a table/feed"""
    id: int = Field(..., description="Request ID (use as snapshot ID)")
    request_type: str = Field(..., description="Type: search_name, search_address, cascade_phone, etc.")
    search_query: Optional[str] = Field(default=None, description="What the user searched for")
    results_count: Optional[int] = Field(default=None, description="Number of results in the snapshot")
    request_date: datetime = Field(..., description="When this search was made")

    class Config:
        from_attributes = True


class SnapshotsListResponse(BaseModel):
    """Paginated list of snapshots"""
    total: int
    snapshots: list[SnapshotListItem]
    page: int
    page_size: int
    total_pages: int


class SnapshotResponse(BaseModel):
    """
    Snapshot in the original search-response format.
    The 'data' field is identical to what the original search endpoint returned,
    so the frontend can reuse the same rendering component.
    """
    request_id: int = Field(..., description="Request ID")
    request_type: str = Field(..., description="Type of the original request")
    search_query: Optional[str] = Field(default=None, description="Original search query")
    request_date: datetime = Field(..., description="When this search was made")
    data: Dict[str, Any] = Field(..., description="Result in the original search-response format")

    class Config:
        from_attributes = True
        json_schema_extra = {
            "example": {
                "request_id": 42,
                "request_type": "search_name",
                "search_query": "Иванов Иван",
                "request_date": "2025-01-15T10:30:00",
                "data": {
                    "total": 2,
                    "results": [],
                    "page": 1,
                    "page_size": 10,
                    "total_pages": 1,
                    "cost": 15.0,
                    "message": "Search completed successfully"
                }
            }
        }


class UserRequestsResponse(BaseModel):
    """User requests history response"""
    total: int = Field(..., description="Total number of requests")
    requests: list[UserRequest] = Field(..., description="List of requests")
    page: int = Field(..., description="Current page")
    page_size: int = Field(..., description="Page size")
    total_pages: int = Field(..., description="Total pages")

    class Config:
        json_schema_extra = {
            "example": {
                "total": 10,
                "requests": [],
                "page": 1,
                "page_size": 10,
                "total_pages": 1
            }
        }


class UserStatistics(BaseModel):
    """User statistics response"""
    total_requests: int = Field(..., description="Total number of requests made")
    free_requests_used: int = Field(..., description="Number of free requests used")
    paid_requests_used: int = Field(..., description="Number of paid requests used")
    total_spent: Decimal = Field(..., description="Total amount spent on requests")
    current_balance: Decimal = Field(..., description="Current balance")
    free_requests_remaining: int = Field(..., description="Free requests remaining")

    class Config:
        json_schema_extra = {
            "example": {
                "total_requests": 25,
                "free_requests_used": 5,
                "paid_requests_used": 20,
                "total_spent": "300.00",
                "current_balance": "100.50",
                "free_requests_remaining": 0
            }
        }
