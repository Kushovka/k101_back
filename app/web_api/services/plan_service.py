"""
Plan service for tariff management operations.
"""
import logging
from decimal import Decimal
from typing import Optional, List, Tuple
from sqlalchemy import select, func, desc
from sqlalchemy.ext.asyncio import AsyncSession
from models import Plan

logger = logging.getLogger(__name__)


class PlanService:
    """Service for plan (tariff) operations"""

    def __init__(self, db_session: AsyncSession):
        self.db = db_session

    async def get_all_plans(
        self,
        include_archived: bool = False
    ) -> Tuple[int, List[Plan]]:
        """
        Get all plans, optionally including archived ones.

        Args:
            include_archived: Whether to include archived plans (default: False)

        Returns:
            Tuple of (total_count, plans)
        """
        # Base query
        base_query = select(Plan)

        # Filter archived plans if needed
        if not include_archived:
            base_query = base_query.where(Plan.archived == False)

        # Get total count
        count_stmt = select(func.count()).select_from(base_query.subquery())
        result = await self.db.execute(count_stmt)
        total_count = result.scalar() or 0

        # Get plans ordered by creation date (newest first)
        stmt = base_query.order_by(desc(Plan.created_at))
        result = await self.db.execute(stmt)
        plans = result.scalars().all()

        return total_count, list(plans)

    async def get_archived_plans(self) -> Tuple[int, List[Plan]]:
        """
        Get only archived plans.

        Returns:
            Tuple of (total_count, plans)
        """
        # Query only archived plans
        base_query = select(Plan).where(Plan.archived == True)

        # Get total count
        count_stmt = select(func.count()).select_from(base_query.subquery())
        result = await self.db.execute(count_stmt)
        total_count = result.scalar() or 0

        # Get plans ordered by updated date (most recently archived first)
        stmt = base_query.order_by(desc(Plan.updated_at))
        result = await self.db.execute(stmt)
        plans = result.scalars().all()

        logger.info(f"Retrieved {total_count} archived plans")
        return total_count, list(plans)

    async def get_plan_by_id(self, plan_id: int) -> Optional[Plan]:
        """
        Get plan by ID.

        Args:
            plan_id: Plan ID

        Returns:
            Plan if found, None otherwise
        """
        stmt = select(Plan).where(Plan.id == plan_id)
        result = await self.db.execute(stmt)
        return result.scalar_one_or_none()

    async def create_plan(
        self,
        plan_name: str,
        price: Decimal,
        month: Optional[int] = None,
        clicks: Optional[int] = None
    ) -> Plan:
        """
        Create a new plan.

        Args:
            plan_name: Name of the plan
            price: Price in RUB
            month: Duration in months (mutually exclusive with clicks)
            clicks: Number of clicks/requests (mutually exclusive with month)

        Returns:
            Created plan
        """
        new_plan = Plan(
            plan_name=plan_name,
            price=price,
            month=month,
            clicks=clicks,
            archived=False
        )

        self.db.add(new_plan)
        await self.db.commit()
        await self.db.refresh(new_plan)

        plan_type = f"Month: {month}" if month else f"Clicks: {clicks}"
        logger.info(f"Created new plan: {plan_name} (ID: {new_plan.id}, Price: {price}, {plan_type})")
        return new_plan

    async def update_plan(
        self,
        plan_id: int,
        plan_name: Optional[str] = None,
        price: Optional[Decimal] = None,
        month: Optional[int] = None,
        clicks: Optional[int] = None
    ) -> Optional[Plan]:
        """
        Update plan information.

        Args:
            plan_id: Plan ID
            plan_name: New plan name (optional)
            price: New price (optional)
            month: New duration (optional, mutually exclusive with clicks)
            clicks: New clicks count (optional, mutually exclusive with month)

        Returns:
            Updated plan if successful, None if not found
        """
        stmt = select(Plan).where(Plan.id == plan_id)
        result = await self.db.execute(stmt)
        plan = result.scalar_one_or_none()

        if not plan:
            return None

        # Update fields
        updated = False
        if plan_name is not None and plan_name != plan.plan_name:
            plan.plan_name = plan_name
            updated = True

        if price is not None and price != plan.price:
            plan.price = price
            updated = True

        if month is not None and month != plan.month:
            plan.month = month
            plan.clicks = None  # Clear clicks when setting month
            updated = True

        if clicks is not None and clicks != plan.clicks:
            plan.clicks = clicks
            plan.month = None  # Clear month when setting clicks
            updated = True

        if updated:
            await self.db.commit()
            await self.db.refresh(plan)
            logger.info(f"Updated plan: {plan.plan_name} (ID: {plan_id})")

        return plan

    async def archive_plan(self, plan_id: int, archived: bool) -> Optional[Plan]:
        """
        Archive or unarchive a plan.

        Args:
            plan_id: Plan ID
            archived: New archived status (True = archived, False = active)

        Returns:
            Updated plan if successful, None if not found
        """
        stmt = select(Plan).where(Plan.id == plan_id)
        result = await self.db.execute(stmt)
        plan = result.scalar_one_or_none()

        if not plan:
            return None

        plan.archived = archived
        await self.db.commit()
        await self.db.refresh(plan)

        status = "archived" if archived else "unarchived"
        logger.info(f"Plan {plan.plan_name} (ID: {plan_id}) {status}")

        return plan

    async def delete_plan(self, plan_id: int) -> bool:
        """
        Delete a plan by ID.

        Args:
            plan_id: Plan ID

        Returns:
            True if plan was deleted, False if plan not found
        """
        stmt = select(Plan).where(Plan.id == plan_id)
        result = await self.db.execute(stmt)
        plan = result.scalar_one_or_none()

        if not plan:
            return False

        plan_name = plan.plan_name
        await self.db.delete(plan)
        await self.db.commit()

        logger.info(f"Deleted plan: {plan_name} (ID: {plan_id})")
        return True
