"""
Service for managing data complaints from users.
Handles creation, listing, and admin review of complaints.
"""
import logging
from typing import Dict, Any, List, Optional, Tuple
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func

from models import DataComplaint, ComplaintStatus, WebUser
from services.opensearch_client import get_opensearch_client

logger = logging.getLogger(__name__)

PARSED_FILES_INDEX = "parsed_files_*"


class ComplaintService:
    """Service for managing data complaints."""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def _doc_exists(self, doc_id: str) -> bool:
        """Check if a document exists in OpenSearch across all parsed_files indices."""
        client = get_opensearch_client()
        try:
            response = await client.search(
                index=PARSED_FILES_INDEX,
                body={"query": {"ids": {"values": [doc_id]}}, "size": 1}
            )
            return response["hits"]["total"]["value"] > 0
        except Exception as e:
            logger.error(f"Error checking document {doc_id}: {e}", exc_info=True)
            raise
        finally:
            await client.close()

    async def create_complaint(
        self,
        doc_id: str,
        message: str,
        user_id: int,
        field_name: Optional[str] = None
    ) -> DataComplaint:
        """
        Create a new data complaint.

        Args:
            doc_id: OpenSearch document ID
            message: Description of the problem
            user_id: User submitting the complaint
            field_name: Optional specific field name

        Returns:
            Created DataComplaint instance

        Raises:
            ValueError: If document not found
        """
        if not await self._doc_exists(doc_id):
            raise ValueError(f"Document not found: {doc_id}")

        complaint = DataComplaint(
            doc_id=doc_id,
            field_name=field_name,
            user_id=user_id,
            message=message,
            status=ComplaintStatus.pending
        )
        self.db.add(complaint)
        await self.db.commit()
        await self.db.refresh(complaint)

        logger.info(f"User {user_id} created complaint #{complaint.id} for doc {doc_id}")
        return complaint

    async def get_complaint_by_id(self, complaint_id: int) -> Optional[DataComplaint]:
        """Get a single complaint by ID."""
        result = await self.db.execute(
            select(DataComplaint).where(DataComplaint.id == complaint_id)
        )
        return result.scalar_one_or_none()

    async def get_complaints(
        self,
        status: Optional[str] = None,
        doc_id: Optional[str] = None,
        user_id: Optional[int] = None,
        page: int = 1,
        page_size: int = 20
    ) -> Tuple[int, List[Dict[str, Any]]]:
        """
        Get complaints with filters (admin view).

        Returns:
            Tuple of (total_count, list of complaint dicts)
        """
        query = select(DataComplaint)
        count_query = select(func.count(DataComplaint.id))

        if status:
            query = query.where(DataComplaint.status == status)
            count_query = count_query.where(DataComplaint.status == status)
        if doc_id:
            query = query.where(DataComplaint.doc_id == doc_id)
            count_query = count_query.where(DataComplaint.doc_id == doc_id)
        if user_id:
            query = query.where(DataComplaint.user_id == user_id)
            count_query = count_query.where(DataComplaint.user_id == user_id)

        total_result = await self.db.execute(count_query)
        total = total_result.scalar() or 0

        offset = (page - 1) * page_size
        query = query.order_by(DataComplaint.created_at.desc())
        query = query.offset(offset).limit(page_size)

        result = await self.db.execute(query)
        complaints = result.scalars().all()

        # Resolve usernames
        all_user_ids = set()
        for c in complaints:
            all_user_ids.add(c.user_id)
            if c.reviewed_by_admin_id:
                all_user_ids.add(c.reviewed_by_admin_id)

        users_map: Dict[int, str] = {}
        if all_user_ids:
            users_result = await self.db.execute(
                select(WebUser.id, WebUser.username).where(WebUser.id.in_(all_user_ids))
            )
            users_map = {row[0]: row[1] for row in users_result}

        items = []
        for c in complaints:
            items.append({
                "id": c.id,
                "doc_id": c.doc_id,
                "field_name": c.field_name,
                "user_id": c.user_id,
                "username": users_map.get(c.user_id),
                "message": c.message,
                "status": c.status.value,
                "reviewed_by_admin_id": c.reviewed_by_admin_id,
                "admin_username": users_map.get(c.reviewed_by_admin_id) if c.reviewed_by_admin_id else None,
                "admin_comment": c.admin_comment,
                "correction_id": c.correction_id,
                "created_at": c.created_at,
                "reviewed_at": c.reviewed_at,
            })

        return total, items

    async def get_user_complaints(
        self,
        user_id: int,
        page: int = 1,
        page_size: int = 20
    ) -> Tuple[int, List[Dict[str, Any]]]:
        """Get complaints for a specific user."""
        return await self.get_complaints(user_id=user_id, page=page, page_size=page_size)

    async def review_complaint(
        self,
        complaint_id: int,
        admin_id: int,
        status: str,
        admin_comment: Optional[str] = None,
        correction_id: Optional[int] = None
    ) -> Optional[DataComplaint]:
        """
        Admin reviews a complaint (resolve/reject).

        Args:
            complaint_id: Complaint ID
            admin_id: Admin user ID
            status: New status (resolved/rejected)
            admin_comment: Optional admin comment
            correction_id: Optional linked correction ID

        Returns:
            Updated DataComplaint or None if not found
        """
        complaint = await self.get_complaint_by_id(complaint_id)
        if not complaint:
            return None

        complaint.status = ComplaintStatus(status)
        complaint.reviewed_by_admin_id = admin_id
        complaint.admin_comment = admin_comment
        complaint.correction_id = correction_id
        complaint.reviewed_at = datetime.utcnow()

        await self.db.commit()
        await self.db.refresh(complaint)

        logger.info(
            f"Admin {admin_id} reviewed complaint #{complaint_id}: {status}"
        )
        return complaint
