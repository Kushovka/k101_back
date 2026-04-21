"""
Service for correcting parsed documents in OpenSearch.
Handles field updates, remapping, deletion, and bulk operations.
"""
import logging
import json
from typing import Dict, Any, List, Optional, Tuple
from uuid import UUID, uuid4
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from opensearchpy import AsyncOpenSearch

from models import DocumentCorrection, CorrectionType, WebUser
from services.opensearch_client import get_opensearch_client

logger = logging.getLogger(__name__)

# OpenSearch index pattern for parsed files (per-group indices)
PARSED_FILES_INDEX = "parsed_files_*"

# Valid main fields that can be updated
VALID_MAIN_FIELDS = {
    "first_name", "last_name", "middle_name",
    "email", "phone",
    "age", "gender", "birthday",
    "snils", "ipn",
    "address", "city"
}


class CorrectionService:
    """Service for managing document corrections in OpenSearch."""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_document(self, doc_id: str) -> Optional[Dict[str, Any]]:
        """
        Get a document from OpenSearch by ID across all parsed_files indices.

        Args:
            doc_id: Document ID in OpenSearch

        Returns:
            Document data (with doc_index field) or None if not found
        """
        client = get_opensearch_client()
        try:
            response = await client.search(
                index=PARSED_FILES_INDEX,
                body={"query": {"ids": {"values": [doc_id]}}, "size": 1}
            )
            if response["hits"]["total"]["value"] == 0:
                logger.warning(f"Document not found: {doc_id}")
                return None
            hit = response["hits"]["hits"][0]
            return {
                "doc_id": doc_id,
                "doc_index": hit["_index"],
                "current_data": hit["_source"],
                "raw_file_id": hit["_source"].get("raw_file_id")
            }
        except Exception as e:
            logger.error(f"Error getting document {doc_id}: {e}", exc_info=True)
            raise
        finally:
            await client.close()

    async def update_document_fields(
        self,
        doc_id: str,
        field_updates: Dict[str, Any],
        user_id: int,
        reason: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Update fields of a single document in OpenSearch.

        Args:
            doc_id: Document ID
            field_updates: Dict of field_name: new_value
            user_id: User making the correction
            reason: Optional reason for the correction

        Returns:
            Dict with success status, updated fields, correction_id
        """
        client = get_opensearch_client()

        try:
            # 1. Get current document
            current_doc = await self.get_document(doc_id)
            if not current_doc:
                return {
                    "success": False,
                    "doc_id": doc_id,
                    "correction_id": None,
                    "updated_fields": [],
                    "message": f"Document not found: {doc_id}"
                }

            current_data = current_doc["current_data"]
            raw_file_id = current_doc.get("raw_file_id")

            # 2. Validate fields
            invalid_fields = [f for f in field_updates.keys()
                              if f not in VALID_MAIN_FIELDS and not f.startswith("additional_data.")]
            if invalid_fields:
                return {
                    "success": False,
                    "doc_id": doc_id,
                    "correction_id": None,
                    "updated_fields": [],
                    "message": f"Invalid fields: {invalid_fields}. Valid fields: {VALID_MAIN_FIELDS}"
                }

            # 3. Build update body and track changes
            update_body = {"doc": {}}
            changes_json = {}

            for field_name, new_value in field_updates.items():
                old_value = current_data.get(field_name)

                # Handle additional_data updates
                if field_name.startswith("additional_data."):
                    sub_field = field_name.replace("additional_data.", "")
                    additional_data = current_data.get("additional_data", {}) or {}
                    old_value = additional_data.get(sub_field)
                    additional_data[sub_field] = new_value
                    update_body["doc"]["additional_data"] = additional_data
                else:
                    update_body["doc"][field_name] = new_value

                changes_json[field_name] = {
                    "old": str(old_value) if old_value is not None else None,
                    "new": str(new_value) if new_value is not None else None
                }

            # 4. Update in OpenSearch (refresh=wait_for — changes visible immediately)
            await client.update(
                index=current_doc["doc_index"],
                id=doc_id,
                body=update_body,
                params={"refresh": "wait_for"}
            )

            # 5. Record correction in PostgreSQL
            correction = DocumentCorrection(
                doc_id=doc_id,
                raw_file_id=UUID(raw_file_id) if raw_file_id else None,
                correction_type=CorrectionType.field_update,
                field_name=list(field_updates.keys())[0] if len(field_updates) == 1 else None,
                old_value=changes_json.get(list(field_updates.keys())[0], {}).get("old") if len(field_updates) == 1 else None,
                new_value=changes_json.get(list(field_updates.keys())[0], {}).get("new") if len(field_updates) == 1 else None,
                changes_json=changes_json if len(field_updates) > 1 else None,
                corrected_by_user_id=user_id,
                reason=reason
            )
            self.db.add(correction)
            await self.db.commit()
            await self.db.refresh(correction)

            logger.info(f"User {user_id} updated document {doc_id}: {list(field_updates.keys())}")

            return {
                "success": True,
                "doc_id": doc_id,
                "correction_id": correction.id,
                "updated_fields": list(field_updates.keys()),
                "message": "Document updated successfully"
            }

        except Exception as e:
            logger.error(f"Error updating document {doc_id}: {e}", exc_info=True)
            await self.db.rollback()
            return {
                "success": False,
                "doc_id": doc_id,
                "correction_id": None,
                "updated_fields": [],
                "message": f"Update failed: {str(e)}"
            }
        finally:
            await client.close()

    async def update_additional_data(
        self,
        doc_id: str,
        updates: List[Dict[str, Any]],
        user_id: int,
        reason: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Update additional_data fields with rename support.

        Each update item has: old_key, optional new_key (rename), optional new_value.
        """
        client = get_opensearch_client()

        try:
            current_doc = await self.get_document(doc_id)
            if not current_doc:
                return {
                    "success": False,
                    "doc_id": doc_id,
                    "correction_id": None,
                    "updated_fields": [],
                    "message": f"Document not found: {doc_id}"
                }

            current_data = current_doc["current_data"]
            raw_file_id = current_doc.get("raw_file_id")
            additional_data = dict(current_data.get("additional_data", {}) or {})
            changes_json = {}
            updated_fields = []

            for item in updates:
                old_key = item["old_key"]
                new_key = item.get("new_key")
                new_value = item.get("new_value")

                if old_key not in additional_data:
                    continue

                old_value = additional_data[old_key]
                target_key = new_key if new_key and new_key != old_key else old_key
                target_value = new_value if new_value is not None else old_value

                # Remove old key if renaming
                if new_key and new_key != old_key:
                    del additional_data[old_key]

                additional_data[target_key] = target_value

                changes_json[old_key] = {
                    "old_key": old_key,
                    "new_key": target_key,
                    "old_value": str(old_value) if old_value is not None else None,
                    "new_value": str(target_value) if target_value is not None else None
                }
                updated_fields.append(target_key)

            if not updated_fields:
                return {
                    "success": False,
                    "doc_id": doc_id,
                    "correction_id": None,
                    "updated_fields": [],
                    "message": "No matching keys found in additional_data"
                }

            # Update in OpenSearch (refresh=wait_for — changes visible immediately)
            await client.update(
                index=current_doc["doc_index"],
                id=doc_id,
                body={"doc": {"additional_data": additional_data}},
                params={"refresh": "wait_for"}
            )

            # Record audit
            correction = DocumentCorrection(
                doc_id=doc_id,
                raw_file_id=UUID(raw_file_id) if raw_file_id else None,
                correction_type=CorrectionType.field_update,
                changes_json=changes_json,
                corrected_by_user_id=user_id,
                reason=reason
            )
            self.db.add(correction)
            await self.db.commit()
            await self.db.refresh(correction)

            logger.info(f"User {user_id} updated additional_data in document {doc_id}: {updated_fields}")

            return {
                "success": True,
                "doc_id": doc_id,
                "correction_id": correction.id,
                "updated_fields": updated_fields,
                "message": "Additional data updated successfully"
            }

        except Exception as e:
            logger.error(f"Error updating additional_data in document {doc_id}: {e}", exc_info=True)
            await self.db.rollback()
            return {
                "success": False,
                "doc_id": doc_id,
                "correction_id": None,
                "updated_fields": [],
                "message": f"Update failed: {str(e)}"
            }
        finally:
            await client.close()

    async def _find_related_doc_ids(
        self,
        doc_data: Dict[str, Any],
        exclude_doc_id: str
    ) -> List[Tuple[str, str]]:
        """
        Find all documents in parsed_files that belong to the same person,
        based on shared identifiers (phone, email, snils, ipn).

        Args:
            doc_data: Source document data (_source from OpenSearch)
            exclude_doc_id: The original doc_id to exclude from results

        Returns:
            List of (doc_id, index) tuples (not including the original)
        """
        should_clauses = []

        phone = doc_data.get("phone")
        if phone:
            should_clauses.append({"term": {"phone.keyword": phone}})

        email = doc_data.get("email")
        if email:
            should_clauses.append({"term": {"email.keyword": email}})

        snils = doc_data.get("snils")
        if snils:
            should_clauses.append({"term": {"snils.keyword": snils}})

        ipn = doc_data.get("ipn")
        if ipn:
            should_clauses.append({"term": {"ipn.keyword": ipn}})

        if not should_clauses:
            return []

        client = get_opensearch_client()
        try:
            query = {
                "query": {
                    "bool": {
                        "should": should_clauses,
                        "minimum_should_match": 1
                    }
                },
                "size": 1000,
                "_source": False
            }

            result = await client.search(index=PARSED_FILES_INDEX, body=query)
            return [
                (hit["_id"], hit["_index"])
                for hit in result["hits"]["hits"]
                if hit["_id"] != exclude_doc_id
            ]
        finally:
            await client.close()

    async def update_main_info(
        self,
        doc_id: str,
        field_updates: Dict[str, Any],
        user_id: int,
        reason: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Update main info fields of a document (only VALID_MAIN_FIELDS).
        Automatically cascades to all related documents (same person).
        """
        client = get_opensearch_client()

        try:
            # Validate fields
            invalid_fields = [f for f in field_updates if f not in VALID_MAIN_FIELDS]
            if invalid_fields:
                return {
                    "success": False,
                    "doc_id": doc_id,
                    "correction_id": None,
                    "updated_fields": [],
                    "total_updated": 0,
                    "related_doc_ids": [],
                    "message": f"Invalid fields: {invalid_fields}. Valid: {VALID_MAIN_FIELDS}"
                }

            current_doc = await self.get_document(doc_id)
            if not current_doc:
                return {
                    "success": False,
                    "doc_id": doc_id,
                    "correction_id": None,
                    "updated_fields": [],
                    "total_updated": 0,
                    "related_doc_ids": [],
                    "message": f"Document not found: {doc_id}"
                }

            current_data = current_doc["current_data"]
            raw_file_id = current_doc.get("raw_file_id")
            changes_json = {}

            for field_name, new_value in field_updates.items():
                old_value = current_data.get(field_name)
                changes_json[field_name] = {
                    "old": str(old_value) if old_value is not None else None,
                    "new": str(new_value) if new_value is not None else None
                }

            # Find related documents (same person)
            related_docs = await self._find_related_doc_ids(current_data, doc_id)
            related_doc_ids = [did for did, _ in related_docs]
            all_docs = [(doc_id, current_doc["doc_index"])] + related_docs

            # Bulk update all related documents
            bulk_body = []
            for did, idx in all_docs:
                bulk_body.append({"update": {"_index": idx, "_id": did}})
                bulk_body.append({"doc": field_updates})

            if bulk_body:
                await client.bulk(body=bulk_body, params={"refresh": "wait_for"})

            # Record audit for the source document
            correction = DocumentCorrection(
                doc_id=doc_id,
                raw_file_id=UUID(raw_file_id) if raw_file_id else None,
                correction_type=CorrectionType.field_update,
                field_name=list(field_updates.keys())[0] if len(field_updates) == 1 else None,
                old_value=changes_json.get(list(field_updates.keys())[0], {}).get("old") if len(field_updates) == 1 else None,
                new_value=changes_json.get(list(field_updates.keys())[0], {}).get("new") if len(field_updates) == 1 else None,
                changes_json=changes_json if len(field_updates) > 1 else None,
                corrected_by_user_id=user_id,
                reason=reason
            )
            self.db.add(correction)

            # Record audit for each related document
            for related_id in related_doc_ids:
                cascade_correction = DocumentCorrection(
                    doc_id=related_id,
                    correction_type=CorrectionType.field_update,
                    changes_json={
                        **changes_json,
                        "cascade_source_doc_id": doc_id
                    },
                    corrected_by_user_id=user_id,
                    reason=f"Каскадная коррекция от {doc_id}" + (f": {reason}" if reason else "")
                )
                self.db.add(cascade_correction)

            await self.db.commit()
            await self.db.refresh(correction)

            logger.info(
                f"User {user_id} updated main info in document {doc_id} "
                f"(+{len(related_doc_ids)} related): {list(field_updates.keys())}"
            )

            return {
                "success": True,
                "doc_id": doc_id,
                "correction_id": correction.id,
                "updated_fields": list(field_updates.keys()),
                "total_updated": len(all_docs),
                "related_doc_ids": related_doc_ids,
                "message": f"Main info updated successfully ({len(all_docs)} documents)"
            }

        except Exception as e:
            logger.error(f"Error updating main info in document {doc_id}: {e}", exc_info=True)
            await self.db.rollback()
            return {
                "success": False,
                "doc_id": doc_id,
                "correction_id": None,
                "updated_fields": [],
                "total_updated": 0,
                "related_doc_ids": [],
                "message": f"Update failed: {str(e)}"
            }
        finally:
            await client.close()

    async def remap_additional_data(
        self,
        doc_id: str,
        remappings: List[Dict[str, str]],
        user_id: int,
        reason: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Remap fields from additional_data to main fields.

        Args:
            doc_id: Document ID
            remappings: List of {"from_field": "additional_data.X", "to_field": "Y"}
            user_id: User making the correction
            reason: Optional reason

        Returns:
            Dict with success status and remapped fields
        """
        client = get_opensearch_client()

        try:
            # 1. Get current document
            current_doc = await self.get_document(doc_id)
            if not current_doc:
                return {
                    "success": False,
                    "doc_id": doc_id,
                    "correction_id": None,
                    "remapped_fields": [],
                    "message": f"Document not found: {doc_id}"
                }

            current_data = current_doc["current_data"]
            raw_file_id = current_doc.get("raw_file_id")
            additional_data = current_data.get("additional_data", {}) or {}

            # 2. Process remappings
            update_body = {"doc": {}}
            remapped_fields = []
            changes_json = {}

            for remap in remappings:
                from_field = remap["from_field"]
                to_field = remap["to_field"]

                # Validate to_field
                if to_field not in VALID_MAIN_FIELDS:
                    return {
                        "success": False,
                        "doc_id": doc_id,
                        "correction_id": None,
                        "remapped_fields": [],
                        "message": f"Invalid target field: {to_field}. Valid fields: {VALID_MAIN_FIELDS}"
                    }

                # Get value from source
                if from_field.startswith("additional_data."):
                    source_key = from_field.replace("additional_data.", "")
                    value = additional_data.get(source_key)

                    if value is None:
                        continue  # Skip if source field doesn't exist

                    # Remove from additional_data
                    if source_key in additional_data:
                        del additional_data[source_key]
                else:
                    # From main field to another main field
                    value = current_data.get(from_field)
                    if value is None:
                        continue
                    update_body["doc"][from_field] = None

                # Set to target field
                old_value = current_data.get(to_field)
                update_body["doc"][to_field] = value

                remapped_fields.append({
                    "from": from_field,
                    "to": to_field,
                    "value": str(value) if value is not None else None
                })

                changes_json[f"{from_field} -> {to_field}"] = {
                    "old": str(old_value) if old_value is not None else None,
                    "new": str(value) if value is not None else None
                }

            if not remapped_fields:
                return {
                    "success": False,
                    "doc_id": doc_id,
                    "correction_id": None,
                    "remapped_fields": [],
                    "message": "No fields to remap (source fields not found)"
                }

            # Update additional_data
            update_body["doc"]["additional_data"] = additional_data

            # 3. Update in OpenSearch (refresh=wait_for — changes visible immediately)
            await client.update(
                index=current_doc["doc_index"],
                id=doc_id,
                body=update_body,
                params={"refresh": "wait_for"}
            )

            # 4. Record correction
            correction = DocumentCorrection(
                doc_id=doc_id,
                raw_file_id=UUID(raw_file_id) if raw_file_id else None,
                correction_type=CorrectionType.remap,
                changes_json=changes_json,
                corrected_by_user_id=user_id,
                reason=reason
            )
            self.db.add(correction)
            await self.db.commit()
            await self.db.refresh(correction)

            logger.info(f"User {user_id} remapped fields in document {doc_id}: {remapped_fields}")

            return {
                "success": True,
                "doc_id": doc_id,
                "correction_id": correction.id,
                "remapped_fields": remapped_fields,
                "message": "Fields remapped successfully"
            }

        except Exception as e:
            logger.error(f"Error remapping fields in document {doc_id}: {e}", exc_info=True)
            await self.db.rollback()
            return {
                "success": False,
                "doc_id": doc_id,
                "correction_id": None,
                "remapped_fields": [],
                "message": f"Remap failed: {str(e)}"
            }
        finally:
            await client.close()

    async def delete_field_value(
        self,
        doc_id: str,
        field_name: str,
        user_id: int,
        reason: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Delete (set to null) a field value in a document.

        Args:
            doc_id: Document ID
            field_name: Field to delete
            user_id: User making the correction
            reason: Optional reason

        Returns:
            Dict with success status and deleted field info
        """
        client = get_opensearch_client()

        try:
            # 1. Get current document
            current_doc = await self.get_document(doc_id)
            if not current_doc:
                return {
                    "success": False,
                    "doc_id": doc_id,
                    "correction_id": None,
                    "deleted_field": field_name,
                    "old_value": None,
                    "message": f"Document not found: {doc_id}"
                }

            current_data = current_doc["current_data"]
            raw_file_id = current_doc.get("raw_file_id")

            # 2. Get old value
            if field_name.startswith("additional_data."):
                sub_field = field_name.replace("additional_data.", "")
                additional_data = current_data.get("additional_data", {}) or {}
                old_value = additional_data.get(sub_field)

                if old_value is None:
                    return {
                        "success": False,
                        "doc_id": doc_id,
                        "correction_id": None,
                        "deleted_field": field_name,
                        "old_value": None,
                        "message": f"Field not found: {field_name}"
                    }

                # Remove from additional_data
                del additional_data[sub_field]
                update_body = {"doc": {"additional_data": additional_data}}
            else:
                if field_name not in VALID_MAIN_FIELDS:
                    return {
                        "success": False,
                        "doc_id": doc_id,
                        "correction_id": None,
                        "deleted_field": field_name,
                        "old_value": None,
                        "message": f"Invalid field: {field_name}"
                    }

                old_value = current_data.get(field_name)
                if old_value is None:
                    return {
                        "success": False,
                        "doc_id": doc_id,
                        "correction_id": None,
                        "deleted_field": field_name,
                        "old_value": None,
                        "message": f"Field already empty: {field_name}"
                    }

                update_body = {"doc": {field_name: None}}

            # 3. Update in OpenSearch (refresh=wait_for — changes visible immediately)
            await client.update(
                index=current_doc["doc_index"],
                id=doc_id,
                body=update_body,
                params={"refresh": "wait_for"}
            )

            # 4. Record correction
            correction = DocumentCorrection(
                doc_id=doc_id,
                raw_file_id=UUID(raw_file_id) if raw_file_id else None,
                correction_type=CorrectionType.delete,
                field_name=field_name,
                old_value=str(old_value) if old_value is not None else None,
                new_value=None,
                corrected_by_user_id=user_id,
                reason=reason
            )
            self.db.add(correction)
            await self.db.commit()
            await self.db.refresh(correction)

            logger.info(f"User {user_id} deleted field {field_name} from document {doc_id}")

            return {
                "success": True,
                "doc_id": doc_id,
                "correction_id": correction.id,
                "deleted_field": field_name,
                "old_value": str(old_value) if old_value is not None else None,
                "message": "Field deleted successfully"
            }

        except Exception as e:
            logger.error(f"Error deleting field {field_name} from document {doc_id}: {e}", exc_info=True)
            await self.db.rollback()
            return {
                "success": False,
                "doc_id": doc_id,
                "correction_id": None,
                "deleted_field": field_name,
                "old_value": None,
                "message": f"Delete failed: {str(e)}"
            }
        finally:
            await client.close()

    async def bulk_update_documents(
        self,
        corrections: List[Dict[str, Any]],
        user_id: int,
        raw_file_id: Optional[UUID] = None,
        reason: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Bulk update multiple documents.

        Args:
            corrections: List of {"doc_id": str, "field_updates": dict}
            user_id: User making the corrections
            raw_file_id: Optional source file ID
            reason: Optional reason for bulk correction

        Returns:
            Dict with success counts and failed doc_ids
        """
        client = get_opensearch_client()
        batch_id = str(uuid4())

        successful = 0
        failed = 0
        failed_docs = []

        try:
            # Resolve actual index for each doc_id in one search
            all_doc_ids = [c["doc_id"] for c in corrections]
            client_resolve = get_opensearch_client()
            try:
                resolve_resp = await client_resolve.search(
                    index=PARSED_FILES_INDEX,
                    body={"query": {"ids": {"values": all_doc_ids}}, "size": len(all_doc_ids), "_source": False}
                )
                doc_index_map = {hit["_id"]: hit["_index"] for hit in resolve_resp["hits"]["hits"]}
            finally:
                await client_resolve.close()

            # Build bulk operations
            bulk_body = []

            for correction in corrections:
                doc_id = correction["doc_id"]
                field_updates = correction["field_updates"]

                # Validate fields
                invalid = [f for f in field_updates.keys()
                           if f not in VALID_MAIN_FIELDS and not f.startswith("additional_data.")]
                if invalid:
                    failed += 1
                    failed_docs.append(doc_id)
                    continue

                doc_index = doc_index_map.get(doc_id)
                if not doc_index:
                    failed += 1
                    failed_docs.append(doc_id)
                    continue

                # Build update action
                update_doc = {}
                for field_name, new_value in field_updates.items():
                    if field_name.startswith("additional_data."):
                        # Handle nested additional_data updates via script
                        pass  # Will handle separately
                    else:
                        update_doc[field_name] = new_value

                bulk_body.append({"update": {"_index": doc_index, "_id": doc_id}})
                bulk_body.append({"doc": update_doc})

            if bulk_body:
                # Execute bulk update
                response = await client.bulk(body=bulk_body, params={"refresh": "wait_for"})

                # Process results
                for i, item in enumerate(response.get("items", [])):
                    update_result = item.get("update", {})
                    correction_data = corrections[i] if i < len(corrections) else None

                    if update_result.get("status") in [200, 201]:
                        successful += 1

                        if correction_data:
                            db_correction = DocumentCorrection(
                                doc_id=correction_data["doc_id"],
                                raw_file_id=raw_file_id,
                                correction_type=CorrectionType.bulk,
                                changes_json=correction_data["field_updates"],
                                corrected_by_user_id=user_id,
                                reason=reason,
                                extra_metadata={"batch_id": batch_id}
                            )
                            self.db.add(db_correction)
                    else:
                        if correction_data:
                            failed += 1
                            failed_docs.append(correction_data["doc_id"])

                await self.db.commit()

            logger.info(f"User {user_id} bulk updated {successful} documents (batch: {batch_id})")

            return {
                "success": failed == 0,
                "total_requested": len(corrections),
                "successful": successful,
                "failed": failed,
                "failed_docs": failed_docs,
                "batch_id": batch_id,
                "message": f"Bulk correction completed: {successful}/{len(corrections)} successful"
            }

        except Exception as e:
            logger.error(f"Error in bulk update: {e}", exc_info=True)
            await self.db.rollback()
            return {
                "success": False,
                "total_requested": len(corrections),
                "successful": 0,
                "failed": len(corrections),
                "failed_docs": [c["doc_id"] for c in corrections],
                "batch_id": batch_id,
                "message": f"Bulk update failed: {str(e)}"
            }
        finally:
            await client.close()

    async def get_correction_history(
        self,
        doc_id: Optional[str] = None,
        raw_file_id: Optional[UUID] = None,
        user_id: Optional[int] = None,
        correction_type: Optional[str] = None,
        page: int = 1,
        page_size: int = 20
    ) -> Tuple[int, List[Dict[str, Any]]]:
        """
        Get correction history with filters.

        Args:
            doc_id: Filter by document ID
            raw_file_id: Filter by source file
            user_id: Filter by user who made corrections
            correction_type: Filter by correction type
            page: Page number
            page_size: Items per page

        Returns:
            Tuple of (total_count, list of corrections)
        """
        # Build query
        query = select(DocumentCorrection)
        count_query = select(func.count(DocumentCorrection.id))

        if doc_id:
            query = query.where(DocumentCorrection.doc_id == doc_id)
            count_query = count_query.where(DocumentCorrection.doc_id == doc_id)

        if raw_file_id:
            query = query.where(DocumentCorrection.raw_file_id == raw_file_id)
            count_query = count_query.where(DocumentCorrection.raw_file_id == raw_file_id)

        if user_id:
            query = query.where(DocumentCorrection.corrected_by_user_id == user_id)
            count_query = count_query.where(DocumentCorrection.corrected_by_user_id == user_id)

        if correction_type:
            query = query.where(DocumentCorrection.correction_type == correction_type)
            count_query = count_query.where(DocumentCorrection.correction_type == correction_type)

        # Get total count
        total_result = await self.db.execute(count_query)
        total = total_result.scalar() or 0

        # Get paginated results
        offset = (page - 1) * page_size
        query = query.order_by(DocumentCorrection.corrected_at.desc())
        query = query.offset(offset).limit(page_size)

        result = await self.db.execute(query)
        corrections = result.scalars().all()

        # Get usernames for corrections
        user_ids = {c.corrected_by_user_id for c in corrections}
        users_result = await self.db.execute(
            select(WebUser.id, WebUser.username).where(WebUser.id.in_(user_ids))
        )
        users_map = {row[0]: row[1] for row in users_result}

        # Build response items
        items = []
        for c in corrections:
            items.append({
                "id": c.id,
                "doc_id": c.doc_id,
                "raw_file_id": c.raw_file_id,
                "correction_type": c.correction_type.value,
                "field_name": c.field_name,
                "old_value": c.old_value,
                "new_value": c.new_value,
                "changes_json": c.changes_json,
                "corrected_by_user_id": c.corrected_by_user_id,
                "corrected_by_username": users_map.get(c.corrected_by_user_id),
                "corrected_at": c.corrected_at,
                "reason": c.reason
            })

        return total, items
