"""
Plan (tariff) schemas for request and response validation.
"""
from pydantic import BaseModel, Field, model_validator
from typing import Optional
from datetime import datetime
from decimal import Decimal


class PlanCreate(BaseModel):
    """
    Schema for creating a new plan.
    Either 'month' or 'clicks' must be provided, but not both.
    """
    plan_name: str = Field(..., min_length=1, max_length=100, description="Name of the plan")
    price: Decimal = Field(..., gt=0, description="Price of the plan in RUB (must be positive)")
    month: Optional[int] = Field(None, gt=0, description="Duration of the plan in months (mutually exclusive with clicks)")
    clicks: Optional[int] = Field(None, gt=0, description="Number of clicks/requests included (mutually exclusive with month)")

    @model_validator(mode='after')
    def validate_month_or_clicks(self):
        """Validate that either month or clicks is provided, but not both"""
        if self.month is not None and self.clicks is not None:
            raise ValueError("Cannot specify both 'month' and 'clicks'. Choose one.")
        if self.month is None and self.clicks is None:
            raise ValueError("Must specify either 'month' or 'clicks'.")
        return self

    class Config:
        json_schema_extra = {
            "examples": [
                {
                    "plan_name": "Premium Monthly",
                    "price": "999.00",
                    "month": 1
                },
                {
                    "plan_name": "Pay Per Click",
                    "price": "499.00",
                    "clicks": 100
                }
            ]
        }


class PlanUpdate(BaseModel):
    """
    Schema for updating a plan.
    All fields are optional. If updating month/clicks, only one can be set.
    """
    plan_name: Optional[str] = Field(None, min_length=1, max_length=100, description="Name of the plan")
    price: Optional[Decimal] = Field(None, gt=0, description="Price of the plan in RUB")
    month: Optional[int] = Field(None, gt=0, description="Duration of the plan in months (mutually exclusive with clicks)")
    clicks: Optional[int] = Field(None, gt=0, description="Number of clicks/requests included (mutually exclusive with month)")

    @model_validator(mode='after')
    def validate_month_or_clicks(self):
        """Validate that month and clicks are not both provided"""
        if self.month is not None and self.clicks is not None:
            raise ValueError("Cannot specify both 'month' and 'clicks'. Choose one.")
        return self

    class Config:
        json_schema_extra = {
            "examples": [
                {
                    "plan_name": "Premium Monthly Updated",
                    "price": "1299.00",
                    "month": 1
                },
                {
                    "plan_name": "Pay Per Click Updated",
                    "price": "599.00",
                    "clicks": 150
                }
            ]
        }


class PlanArchive(BaseModel):
    """Schema for archiving/unarchiving a plan"""
    archived: bool = Field(..., description="Set plan archived status (True = archived, False = active)")

    class Config:
        json_schema_extra = {
            "example": {
                "archived": True
            }
        }


class PlanResponse(BaseModel):
    """Schema for plan response"""
    id: int = Field(..., description="Plan ID")
    plan_name: str = Field(..., description="Name of the plan")
    price: Decimal = Field(..., description="Price of the plan in RUB")
    month: Optional[int] = Field(None, description="Duration of the plan in months (if month-based)")
    clicks: Optional[int] = Field(None, description="Number of clicks/requests included (if click-based)")
    archived: bool = Field(..., description="Whether the plan is archived")
    created_at: datetime = Field(..., description="Creation timestamp")
    updated_at: datetime = Field(..., description="Last update timestamp")

    class Config:
        from_attributes = True
        json_schema_extra = {
            "examples": [
                {
                    "id": 1,
                    "plan_name": "Premium Monthly",
                    "price": "999.00",
                    "month": 1,
                    "clicks": None,
                    "archived": False,
                    "created_at": "2025-01-15T10:00:00",
                    "updated_at": "2025-01-15T10:00:00"
                },
                {
                    "id": 2,
                    "plan_name": "Pay Per Click",
                    "price": "499.00",
                    "month": None,
                    "clicks": 100,
                    "archived": False,
                    "created_at": "2025-01-15T10:00:00",
                    "updated_at": "2025-01-15T10:00:00"
                }
            ]
        }


class PlansListResponse(BaseModel):
    """Schema for list of plans response"""
    total: int = Field(..., description="Total number of plans")
    plans: list[PlanResponse] = Field(..., description="List of plans")

    class Config:
        json_schema_extra = {
            "example": {
                "total": 2,
                "plans": [
                    {
                        "id": 1,
                        "plan_name": "Premium Monthly",
                        "price": "999.00",
                        "month": 1,
                        "clicks": None,
                        "archived": False,
                        "created_at": "2025-01-15T10:00:00",
                        "updated_at": "2025-01-15T10:00:00"
                    },
                    {
                        "id": 2,
                        "plan_name": "Pay Per Click",
                        "price": "499.00",
                        "month": None,
                        "clicks": 100,
                        "archived": False,
                        "created_at": "2025-01-15T10:00:00",
                        "updated_at": "2025-01-15T10:00:00"
                    }
                ]
            }
        }
