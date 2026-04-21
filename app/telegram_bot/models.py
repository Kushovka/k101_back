from datetime import datetime
from decimal import Decimal
from typing import Optional, List
from sqlalchemy import (
    Integer, String, Boolean, TIMESTAMP, Enum,
    ForeignKey, Numeric,func, BigInteger
)
from sqlalchemy.orm import (
    Mapped, mapped_column, declarative_base,
    relationship
)
import enum

Base = declarative_base()


class UserRole(str, enum.Enum):
    user = "user"
    moderator = "moderator"
    admin = "admin"


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_telegram_id: Mapped[int] = mapped_column(BigInteger, unique=True, nullable=False)
    username: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    first_name: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    last_name: Mapped[Optional[str]] = mapped_column(String, nullable=True)

    # ✅ Баланс с точностью до двух знаков
    balance: Mapped[Decimal] = mapped_column(
        Numeric(10, 2), nullable=False, server_default="0.00"
    )

    role: Mapped[UserRole] = mapped_column(
        Enum(UserRole), nullable=False, default=UserRole.user
    )

    free_requests_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    registration_date: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=func.now()
    )

    is_blocked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    # Реферальная система: telegram_id пользователя, который пригласил
    referred_by: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True, default=None)

    requests: Mapped[List["UserRequest"]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan"
    )

class UserRequest(Base):
    __tablename__ = "users_requests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True
    )

    request_type: Mapped[str] = mapped_column(String, nullable=False)

    request_cost: Mapped[Optional[float]] = mapped_column(
        Numeric(10, 2), nullable=True
    )

    status: Mapped[str] = mapped_column(String, nullable=False)

    request_date: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=func.now()
    )

    user: Mapped[User] = relationship(back_populates="requests")