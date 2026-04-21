"""
User service for profile management, balance operations, and request history.
"""
import logging
from decimal import Decimal
from typing import Optional, List, Tuple, Any, Dict, FrozenSet
from sqlalchemy import select, func, desc, asc
from sqlalchemy.ext.asyncio import AsyncSession
from models import WebUser, WebUserRequest, UserRole, RequestType
from config import settings

logger = logging.getLogger(__name__)


class UserService:
    """Service for user operations"""

    def __init__(self, db_session: AsyncSession):
        self.db = db_session

    async def get_user_profile(self, user_id: int) -> Optional[WebUser]:
        """
        Get user profile by ID.

        Args:
            user_id: User ID

        Returns:
            WebUser if found, None otherwise
        """
        stmt = select(WebUser).where(WebUser.id == user_id)
        result = await self.db.execute(stmt)
        return result.scalar_one_or_none()

    async def update_profile(
        self,
        user_id: int,
        email: Optional[str] = None,
        first_name: Optional[str] = None,
        last_name: Optional[str] = None
    ) -> Optional[WebUser]:
        """
        Update user profile.

        Args:
            user_id: User ID
            email: New email (optional)
            first_name: New first name (optional)
            last_name: New last name (optional)

        Returns:
            Updated WebUser if successful, None otherwise

        Raises:
            ValueError: If email already exists for another user
        """
        stmt = select(WebUser).where(WebUser.id == user_id)
        result = await self.db.execute(stmt)
        user = result.scalar_one_or_none()

        if not user:
            return None

        # Check if email is already taken by another user
        if email and email != user.email:
            stmt = select(WebUser).where(WebUser.email == email, WebUser.id != user_id)
            result = await self.db.execute(stmt)
            existing_email = result.scalar_one_or_none()
            if existing_email:
                raise ValueError("Email already exists")

        # Update fields
        if email is not None:
            user.email = email
        if first_name is not None:
            user.first_name = first_name
        if last_name is not None:
            user.last_name = last_name

        await self.db.commit()
        await self.db.refresh(user)

        logger.info(f"Profile updated for user: {user.username}")
        return user

    async def deposit_balance(self, user_id: int, amount: Decimal) -> Optional[Decimal]:
        """
        Deposit amount to user balance.

        Args:
            user_id: User ID
            amount: Amount to deposit

        Returns:
            New balance if successful, None otherwise
        """
        if amount <= 0:
            raise ValueError("Amount must be positive")

        stmt = select(WebUser).where(WebUser.id == user_id)
        result = await self.db.execute(stmt)
        user = result.scalar_one_or_none()

        if not user:
            return None

        user.balance += amount
        await self.db.commit()
        await self.db.refresh(user)

        logger.info(f"Balance deposited for user {user.username}: +{amount} RUB (new balance: {user.balance})")
        return user.balance

    async def check_and_deduct_balance(
        self,
        user_id: int,
        cost: Decimal,
        request_type: str,
        search_query: Optional[str] = None
    ) -> Tuple[bool, Optional[Any], Optional[int], bool, int]:
        """
        Check if user has sufficient funds and deduct cost.
        Uses free requests first, then balance.

        Args:
            user_id: User ID
            cost: Cost of the operation
            request_type: Type of request (search_name, search_phone, etc.)
            search_query: Optional search query for audit

        Returns:
            Tuple of (success, error, request_id, was_free, free_requests_remaining)
            - error is a structured dict on failure, None on success
            - was_free: True if a free request was consumed
            - free_requests_remaining: remaining free requests count after this operation
        """
        stmt = select(WebUser).where(WebUser.id == user_id)
        result = await self.db.execute(stmt)
        user = result.scalar_one_or_none()

        if not user:
            return False, {"error": "user_not_found", "message": "User not found"}, None, False, 0

        if user.is_blocked:
            return False, {"error": "user_blocked", "message": "User is blocked"}, None, False, 0

        # Admins and moderators never pay for any request
        if user.role in (UserRole.admin, UserRole.moderator):
            request_id = await self._log_request(user_id, request_type, Decimal("0.00"), "success", search_query, None)
            return True, None, request_id, False, user.free_requests_count

        actual_cost = Decimal("0.00")
        was_free = False

        # Try to use free requests first
        if user.free_requests_count > 0:
            user.free_requests_count -= 1
            await self.db.commit()
            was_free = True
            logger.info(f"Free request used for user {user.username} (remaining: {user.free_requests_count})")
        else:
            # Use balance
            cost_decimal = Decimal(str(cost))
            if user.balance < cost_decimal:
                request_id = await self._log_request(user_id, request_type, cost_decimal, "insufficient_funds", search_query, 0)
                return False, {
                    "error": "insufficient_funds",
                    "message": f"Insufficient funds. Required: {cost} RUB, Available: {user.balance} RUB",
                    "required": float(cost),
                    "available": float(user.balance),
                    "free_requests_remaining": 0,
                }, request_id, False, 0

            user.balance -= cost_decimal
            actual_cost = cost_decimal
            await self.db.commit()
            logger.info(f"Balance deducted for user {user.username}: -{cost} RUB (new balance: {user.balance})")

        free_remaining = user.free_requests_count
        # Log successful request
        request_id = await self._log_request(user_id, request_type, actual_cost, "success", search_query, None)
        return True, None, request_id, was_free, free_remaining

    async def _log_request(
        self,
        user_id: int,
        request_type: str,
        cost: Decimal,
        status: str,
        search_query: Optional[str] = None,
        results_count: Optional[int] = None
    ) -> int:
        """
        Log user request to database.

        Args:
            user_id: User ID
            request_type: Type of request
            cost: Cost of request
            status: Request status
            search_query: Optional search query
            results_count: Optional number of results

        Returns:
            ID of the created request record
        """
        request = WebUserRequest(
            user_id=user_id,
            request_type=request_type,
            request_cost=cost,
            status=status,
            search_query=search_query,
            results_count=results_count
        )
        self.db.add(request)
        await self.db.flush()   # populate request.id without full commit
        request_id = request.id
        await self.db.commit()

        logger.info(f"Request logged: user_id={user_id}, type={request_type}, cost={cost}, status={status}, id={request_id}")
        return request_id

    async def update_request_snapshot(
        self,
        request_id: int,
        results_count: int,
        result_snapshot: Dict[str, Any],
        search_query: Optional[str] = None,
        request_cost: Optional[Decimal] = None,
    ) -> None:
        """
        Update an existing request log entry with search result snapshot.

        Args:
            request_id: ID of the request to update
            results_count: Number of results found
            result_snapshot: Full formatted result returned to the user
            search_query: Optional human-readable label to replace the raw entity_id
            request_cost: Optional actual cost to update (overrides the initial placeholder cost)
        """
        stmt = select(WebUserRequest).where(WebUserRequest.id == request_id)
        result = await self.db.execute(stmt)
        request = result.scalar_one_or_none()

        if not request:
            logger.warning(f"Cannot update snapshot: request {request_id} not found")
            return

        request.results_count = results_count
        request.result_snapshot = result_snapshot
        if search_query is not None:
            request.search_query = search_query
        if request_cost is not None:
            request.request_cost = request_cost
        await self.db.commit()
        logger.debug(f"Snapshot saved for request {request_id}: {results_count} results")

    async def get_request_detail(
        self,
        user_id: int,
        request_id: int
    ) -> Optional[WebUserRequest]:
        """
        Get a single request by ID, only if it belongs to the given user.

        Args:
            user_id: ID of the authenticated user
            request_id: ID of the request to fetch

        Returns:
            WebUserRequest if found and owned by the user, None otherwise
        """
        stmt = select(WebUserRequest).where(
            WebUserRequest.id == request_id,
            WebUserRequest.user_id == user_id
        )
        result = await self.db.execute(stmt)
        return result.scalar_one_or_none()

    async def get_user_snapshots(
        self,
        user_id: int,
        page: int = 1,
        page_size: int = 10,
        exclude_types: Optional[FrozenSet[RequestType]] = None,
    ) -> Tuple[int, List[WebUserRequest], int]:
        """
        Get paginated list of requests that have a saved result snapshot.

        Args:
            user_id: User ID
            page: Page number (starting from 1)
            page_size: Number of results per page
            exclude_types: Request types to exclude from results

        Returns:
            Tuple of (total_count, requests, total_pages)
        """
        conditions = [
            WebUserRequest.user_id == user_id,
            WebUserRequest.result_snapshot.isnot(None),
        ]
        if exclude_types:
            conditions.append(
                WebUserRequest.request_type.notin_([t.value for t in exclude_types])
            )
        base_filter = tuple(conditions)

        count_stmt = select(func.count()).select_from(WebUserRequest).where(*base_filter)
        result = await self.db.execute(count_stmt)
        total_count = result.scalar() or 0

        offset = (page - 1) * page_size
        total_pages = (total_count + page_size - 1) // page_size if total_count > 0 else 0

        stmt = (
            select(WebUserRequest)
            .where(*base_filter)
            .order_by(desc(WebUserRequest.request_date))
            .offset(offset)
            .limit(page_size)
        )
        result = await self.db.execute(stmt)
        return total_count, list(result.scalars().all()), total_pages

    async def get_user_requests(
        self,
        user_id: int,
        page: int = 1,
        page_size: int = 10,
        exclude_types: Optional[FrozenSet[RequestType]] = None,
    ) -> Tuple[int, List[WebUserRequest], int]:
        """
        Get user request history with pagination.

        Args:
            user_id: User ID
            page: Page number (starting from 1)
            page_size: Number of results per page
            exclude_types: Request types to exclude from results

        Returns:
            Tuple of (total_count, requests, total_pages)
        """
        conditions = [WebUserRequest.user_id == user_id]
        if exclude_types:
            conditions.append(
                WebUserRequest.request_type.notin_([t.value for t in exclude_types])
            )
        base_filter = tuple(conditions)

        count_stmt = select(func.count()).select_from(WebUserRequest).where(*base_filter)
        result = await self.db.execute(count_stmt)
        total_count = result.scalar() or 0

        offset = (page - 1) * page_size
        total_pages = (total_count + page_size - 1) // page_size if total_count > 0 else 0

        stmt = (
            select(WebUserRequest)
            .where(*base_filter)
            .order_by(desc(WebUserRequest.request_date))
            .offset(offset)
            .limit(page_size)
        )
        result = await self.db.execute(stmt)
        return total_count, list(result.scalars().all()), total_pages

    async def get_user_statistics(self, user_id: int) -> Optional[dict]:
        """
        Get user statistics.

        Args:
            user_id: User ID

        Returns:
            Dictionary with statistics if user found, None otherwise
        """
        # Get user
        stmt = select(WebUser).where(WebUser.id == user_id)
        result = await self.db.execute(stmt)
        user = result.scalar_one_or_none()

        if not user:
            return None

        # Count total requests
        count_stmt = select(func.count()).select_from(WebUserRequest).where(
            WebUserRequest.user_id == user_id
        )
        result = await self.db.execute(count_stmt)
        total_requests = result.scalar() or 0

        # Count free requests used
        free_count_stmt = select(func.count()).select_from(WebUserRequest).where(
            WebUserRequest.user_id == user_id,
            WebUserRequest.request_cost == 0
        )
        result = await self.db.execute(free_count_stmt)
        free_requests_used = result.scalar() or 0

        # Count paid requests used
        paid_count_stmt = select(func.count()).select_from(WebUserRequest).where(
            WebUserRequest.user_id == user_id,
            WebUserRequest.request_cost > 0
        )
        result = await self.db.execute(paid_count_stmt)
        paid_requests_used = result.scalar() or 0

        # Calculate total spent
        spent_stmt = select(func.sum(WebUserRequest.request_cost)).where(
            WebUserRequest.user_id == user_id
        )
        result = await self.db.execute(spent_stmt)
        total_spent = result.scalar() or Decimal("0.00")

        return {
            "total_requests": total_requests,
            "free_requests_used": free_requests_used,
            "paid_requests_used": paid_requests_used,
            "total_spent": total_spent,
            "current_balance": user.balance,
            "free_requests_remaining": user.free_requests_count
        }

    # ============================================================================
    # Admin methods for user management
    # ============================================================================

    async def get_all_users(
        self,
        page: int = 1,
        page_size: int = 20,
        search: Optional[str] = None,
        sort_by: str = "id",
        sort_order: str = "asc"
    ) -> Tuple[int, List[WebUser], int]:
        """
        Get all users with pagination and optional search.
        Admin-only method for user management.

        Args:
            page: Page number (starting from 1)
            page_size: Number of results per page
            search: Optional search query (username, email, name)

        Returns:
            Tuple of (total_count, users, total_pages)
        """
        # Base query
        base_query = select(WebUser)

        # Apply search filter if provided
        if search:
            search_term = f"%{search}%"
            base_query = base_query.where(
                (WebUser.username.ilike(search_term)) |
                (WebUser.email.ilike(search_term)) |
                (WebUser.first_name.ilike(search_term)) |
                (WebUser.last_name.ilike(search_term))
            )

        # Get total count
        count_stmt = select(func.count()).select_from(base_query.subquery())
        result = await self.db.execute(count_stmt)
        total_count = result.scalar() or 0

        # Calculate pagination
        offset = (page - 1) * page_size
        total_pages = (total_count + page_size - 1) // page_size if total_count > 0 else 0

        # Apply sorting
        sort_column_map = {
            "id": WebUser.id,
            "first_name": WebUser.first_name,
            "last_name": WebUser.last_name,
            "username": WebUser.username,
            "email": WebUser.email,
            "role": WebUser.role,
            "last_login": WebUser.last_login,
        }
        sort_col = sort_column_map.get(sort_by, WebUser.id)
        order_fn = desc if sort_order == "desc" else asc

        # Get users with pagination
        stmt = base_query.order_by(order_fn(sort_col)).offset(offset).limit(page_size)
        result = await self.db.execute(stmt)
        users = result.scalars().all()

        return total_count, list(users), total_pages

    async def get_user_by_id(self, user_id: int) -> Optional[WebUser]:
        """
        Get user by ID.
        Admin-only method for user management.

        Args:
            user_id: User ID

        Returns:
            WebUser if found, None otherwise
        """
        stmt = select(WebUser).where(WebUser.id == user_id)
        result = await self.db.execute(stmt)
        return result.scalar_one_or_none()

    async def update_user_by_admin(
        self,
        user_id: int,
        email: Optional[str] = None,
        first_name: Optional[str] = None,
        last_name: Optional[str] = None
    ) -> Optional[WebUser]:
        """
        Update user information by admin.
        Admin-only method with extended permissions.

        Args:
            user_id: User ID
            email: New email (optional)
            first_name: New first name (optional)
            last_name: New last name (optional)

        Returns:
            Updated WebUser if successful, None otherwise

        Raises:
            ValueError: If email already exists for another user
        """
        stmt = select(WebUser).where(WebUser.id == user_id)
        result = await self.db.execute(stmt)
        user = result.scalar_one_or_none()

        if not user:
            return None

        # Check if email is already taken by another user
        if email and email != user.email:
            stmt = select(WebUser).where(WebUser.email == email, WebUser.id != user_id)
            result = await self.db.execute(stmt)
            existing_email = result.scalar_one_or_none()
            if existing_email:
                raise ValueError(f"Email {email} is already in use by another user")

        # Update fields
        updated = False
        if email is not None and email != user.email:
            user.email = email
            updated = True
            logger.info(f"Admin updated email for user {user.username}: {email}")

        if first_name is not None and first_name != user.first_name:
            user.first_name = first_name
            updated = True

        if last_name is not None and last_name != user.last_name:
            user.last_name = last_name
            updated = True

        if updated:
            await self.db.commit()
            await self.db.refresh(user)
            logger.info(f"Admin updated profile for user: {user.username}")

        return user

    async def toggle_user_blocked(self, user_id: int, is_blocked: bool) -> Optional[WebUser]:
        """
        Toggle user blocked status (activate/deactivate account).
        Admin-only method for user management.

        Args:
            user_id: User ID
            is_blocked: New blocked status (True = blocked, False = active)

        Returns:
            Updated WebUser if successful, None otherwise
        """
        stmt = select(WebUser).where(WebUser.id == user_id)
        result = await self.db.execute(stmt)
        user = result.scalar_one_or_none()

        if not user:
            return None

        user.is_blocked = is_blocked
        await self.db.commit()
        await self.db.refresh(user)

        status = "blocked" if is_blocked else "activated"
        logger.info(f"Admin {status} user: {user.username} (ID: {user_id})")

        return user

    async def delete_user(self, user_id: int) -> bool:
        """
        Delete user by ID.
        Admin-only method. Cascades delete to related records (requests, tokens).

        Args:
            user_id: User ID

        Returns:
            True if user was deleted, False if user not found
        """
        stmt = select(WebUser).where(WebUser.id == user_id)
        result = await self.db.execute(stmt)
        user = result.scalar_one_or_none()

        if not user:
            return False

        username = user.username
        await self.db.delete(user)
        await self.db.commit()

        logger.info(f"Admin deleted user: {username} (ID: {user_id})")
        return True

    async def admin_topup_balance(
        self,
        user_id: int,
        amount: Decimal,
        admin_id: int,
        reason: Optional[str] = None
    ) -> Optional[dict]:
        """
        Admin-only method to top-up user balance without payment.

        Args:
            user_id: User ID to top-up
            amount: Amount to add (must be positive)
            admin_id: Admin user ID performing the operation
            reason: Optional reason for the top-up

        Returns:
            Dictionary with operation details if successful, None if user not found

        Raises:
            ValueError: If amount is not positive
        """
        if amount <= 0:
            raise ValueError("Amount must be positive")

        stmt = select(WebUser).where(WebUser.id == user_id)
        result = await self.db.execute(stmt)
        user = result.scalar_one_or_none()

        if not user:
            return None

        previous_balance = user.balance
        user.balance += amount
        await self.db.commit()
        await self.db.refresh(user)

        # Log the admin action
        reason_text = f" (reason: {reason})" if reason else ""
        logger.info(
            f"Admin ID {admin_id} topped up user {user.username} (ID: {user_id}): "
            f"+{amount} RUB{reason_text} (balance: {previous_balance} -> {user.balance})"
        )

        return {
            "user_id": user.id,
            "username": user.username,
            "previous_balance": previous_balance,
            "amount_added": amount,
            "new_balance": user.balance,
            "reason": reason
        }

    async def get_user_detail_with_stats(self, user_id: int) -> Optional[dict]:
        """
        Get detailed user information with statistics.
        Admin-only method for detailed user view.

        Args:
            user_id: User ID

        Returns:
            Dictionary with user details and stats if found, None otherwise
        """
        # Get user
        stmt = select(WebUser).where(WebUser.id == user_id)
        result = await self.db.execute(stmt)
        user = result.scalar_one_or_none()

        if not user:
            return None

        # Get statistics
        stats = await self.get_user_statistics(user_id)

        # Get recent requests (last 10)
        recent_requests_stmt = (
            select(WebUserRequest)
            .where(WebUserRequest.user_id == user_id)
            .order_by(desc(WebUserRequest.request_date))
            .limit(10)
        )
        result = await self.db.execute(recent_requests_stmt)
        recent_requests = result.scalars().all()

        return {
            "id": user.id,
            "username": user.username,
            "email": user.email,
            "first_name": user.first_name,
            "last_name": user.last_name,
            "telegram_username": user.telegram_username,
            "role": user.role.value,
            "is_blocked": user.is_blocked,
            "balance": user.balance,
            "free_requests_count": user.free_requests_count,
            "registration_date": user.registration_date,
            "last_login": user.last_login,
            "total_requests": stats["total_requests"],
            "total_spent": stats["total_spent"],
            "recent_requests": [
                {
                    "id": req.id,
                    "request_type": req.request_type,
                    "request_cost": req.request_cost,
                    "status": req.status,
                    "request_date": req.request_date,
                    "search_query": req.search_query,
                    "results_count": req.results_count
                }
                for req in recent_requests
            ]
        }
