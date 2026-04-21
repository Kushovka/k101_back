"""
File management service for web API.
Handles file listing, updates, and content viewing.
"""
import logging
from pathlib import Path
from datetime import date
from typing import Optional, Dict, Any, List, Tuple
from uuid import UUID
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)


class FileService:
    """Service for managing uploaded files and their metadata"""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_files_list(
        self,
        page: int = 1,
        page_size: int = 10,
        status_filter: Optional[List[str]] = None,
        search_query: Optional[str] = None,
        user_id: Optional[int] = None,
        sort_order: str = "newest",
        date_filter: Optional[date] = None
    ) -> Tuple[List[Dict[str, Any]], int]:
        """
        Get paginated list of files with filters.

        Args:
            page: Page number (1-based)
            page_size: Number of files per page
            status_filter: Filter by processing_status (one or more statuses)
            search_query: Search in file_name or file_description
            user_id: Filter by uploaded_by_user_id (for user-specific files)
            sort_order: Sort order by date - "newest" (default) or "oldest"

        Returns:
            Tuple of (files_list, total_count)
        """
        # Build WHERE conditions
        where_conditions = []
        params = {}

        if status_filter:
            if len(status_filter) == 1:
                where_conditions.append("processing_status = :status_0")
                params["status_0"] = status_filter[0]
            else:
                placeholders = ", ".join(f":status_{i}" for i in range(len(status_filter)))
                where_conditions.append(f"processing_status IN ({placeholders})")
                for i, s in enumerate(status_filter):
                    params[f"status_{i}"] = s

        if search_query:
            where_conditions.append(
                "(file_name ILIKE :search OR file_description ILIKE :search)"
            )
            params["search"] = f"%{search_query}%"

        if user_id:
            where_conditions.append("uploaded_by_user_id = :user_id")
            params["user_id"] = user_id

        if date_filter:
            where_conditions.append("upload_date::date = :date_filter")
            params["date_filter"] = date_filter

        where_clause = "WHERE " + " AND ".join(where_conditions) if where_conditions else ""

        # Get total count
        count_query = f"""
            SELECT COUNT(*)
            FROM raw_files
            {where_clause}
        """

        result = await self.db.execute(text(count_query), params)
        total_count = result.scalar() or 0

        # Calculate offset
        offset = (page - 1) * page_size

        # Determine sort direction
        order_direction = "ASC" if sort_order == "oldest" else "DESC"

        # Get paginated files
        files_query = f"""
            SELECT
                id,
                file_name,
                file_description,
                COALESCE(file_description, file_name) as display_name,
                file_size,
                file_type,
                processing_status,
                upload_date,
                uploaded_by_user_id,
                processing_started_at,
                processing_completed_at,
                total_rows,
                valid_rows,
                invalid_rows,
                extracted_entities,
                error_message,
                error_code,
                quality_score,
                needs_review,
                s3_bucket,
                s3_key,
                file_group,
                created_at,
                updated_at
            FROM raw_files
            {where_clause}
            ORDER BY created_at {order_direction}
            LIMIT :limit OFFSET :offset
        """

        params["limit"] = page_size
        params["offset"] = offset

        result = await self.db.execute(text(files_query), params)
        files = [dict(row._mapping) for row in result.fetchall()]

        logger.info(f"Retrieved {len(files)} files (page {page}, total {total_count})")

        return files, total_count

    async def get_status_counts(self, user_id: Optional[int] = None) -> Dict[str, Any]:
        """
        Get file counts grouped by processing_status.

        Args:
            user_id: Filter by uploaded_by_user_id (None for admin - all files)

        Returns:
            Dict with total count and per-status counts
        """
        where_clause = ""
        params = {}
        if user_id:
            where_clause = "WHERE uploaded_by_user_id = :user_id"
            params["user_id"] = user_id

        query = f"""
            SELECT
                processing_status,
                COUNT(*) as count
            FROM raw_files
            {where_clause}
            GROUP BY processing_status
        """

        result = await self.db.execute(text(query), params)
        rows = result.fetchall()

        known_order = ["uploaded", "queued", "pending", "extracting", "extracted", "reprocessing", "reprocessed", "failed", "paused"]
        counts = {row.processing_status: row.count for row in rows if row.processing_status}

        # Include all statuses actually present in DB, in known order first, then unknown ones
        present_statuses = set(counts.keys())
        ordered = [s for s in known_order if s in present_statuses]
        ordered += sorted(present_statuses - set(known_order))

        statuses = [{"status": s, "count": counts[s]} for s in ordered]
        total = sum(counts.values())

        logger.info(f"Retrieved status counts: {counts}")
        return {"total": total, "statuses": statuses}

    async def get_file_by_id(self, file_id: UUID) -> Optional[Dict[str, Any]]:
        """
        Get file information by ID.

        Args:
            file_id: UUID of the file

        Returns:
            File information dict or None if not found
        """
        query = """
            SELECT
                rf.id,
                rf.file_name,
                rf.file_description,
                COALESCE(rf.file_description, rf.file_name) as display_name,
                rf.file_size,
                rf.file_type,
                rf.file_hash,
                rf.processing_status,
                rf.upload_date,
                rf.uploaded_by_user_id,
                rf.processing_started_at,
                rf.processing_completed_at,
                rf.total_rows,
                rf.valid_rows,
                rf.invalid_rows,
                rf.extracted_entities,
                rf.error_message,
                rf.error_code,
                rf.quality_score,
                rf.needs_review,
                rf.s3_bucket,
                rf.s3_key,
                rf.s3_etag,
                rf.file_group,
                rf.created_at,
                rf.updated_at,
                rf.opensearch_verified,
                pq.celery_task_id
            FROM raw_files rf
            LEFT JOIN parsing_queue pq ON pq.raw_file_id = rf.id
            WHERE rf.id = :file_id
            LIMIT 1
        """

        result = await self.db.execute(text(query), {"file_id": str(file_id)})
        row = result.fetchone()

        if not row:
            logger.warning(f"File not found: {file_id}")
            return None

        file_info = dict(row._mapping)
        logger.info(f"Retrieved file info: {file_id}")

        return file_info

    async def update_file_description(
        self,
        file_id: UUID,
        file_description: str
    ) -> bool:
        """
        Update file description (alias).

        Args:
            file_id: UUID of the file
            file_description: New description

        Returns:
            True if updated successfully, False if file not found
        """
        query = """
            UPDATE raw_files
            SET file_description = :description,
                updated_at = NOW()
            WHERE id = :file_id
        """

        result = await self.db.execute(
            text(query),
            {
                "file_id": str(file_id),
                "description": file_description
            }
        )

        await self.db.commit()

        if result.rowcount == 0:
            logger.warning(f"File not found for update: {file_id}")
            return False

        logger.info(f"Updated file description: {file_id} -> '{file_description}'")
        return True

    async def update_file_group(
        self,
        file_id: UUID,
        file_group: str
    ) -> bool:
        """
        Update file group/category (manual classification).

        Args:
            file_id: UUID of the file
            file_group: New group name

        Returns:
            True if updated successfully, False if file not found
        """
        query = """
            UPDATE raw_files
            SET file_group = :file_group,
                manually_verified = TRUE,
                updated_at = NOW()
            WHERE id = :file_id
        """

        result = await self.db.execute(
            text(query),
            {
                "file_id": str(file_id),
                "file_group": file_group
            }
        )

        await self.db.commit()

        if result.rowcount == 0:
            logger.warning(f"File not found for group update: {file_id}")
            return False

        logger.info(f"Updated file group: {file_id} -> '{file_group}'")
        return True

    async def get_file_content(
        self,
        file_id: UUID,
        limit: int = 100,
        offset: int = 0
    ) -> Optional[Dict[str, Any]]:
        """
        Get parsed content (records) from a file.

        Args:
            file_id: UUID of the file
            limit: Max number of records to return
            offset: Number of records to skip

        Returns:
            Dict with file info and records, or None if file not found
        """
        # First, check if file exists
        file_info = await self.get_file_by_id(file_id)
        if not file_info:
            return None

        # Get records from parsed_files index
        from services.opensearch_client import get_file_records

        try:
            opensearch_result = await get_file_records(
                file_id=str(file_id),
                limit=limit,
                offset=offset
            )

            return {
                "file_id": file_id,
                "file_name": file_info["file_name"],
                "file_description": file_info.get("file_description"),
                "total_records": opensearch_result["total"],
                "returned_records": len(opensearch_result["records"]),
                "offset": offset,
                "limit": limit,
                "records": opensearch_result["records"]
            }

        except Exception as e:
            logger.error(f"Error fetching file content from OpenSearch: {e}", exc_info=True)
            # Fallback to empty records on error
            return {
                "file_id": file_id,
                "file_name": file_info["file_name"],
                "file_description": file_info.get("file_description"),
                "total_records": file_info.get("total_rows", 0),
                "returned_records": 0,
                "offset": offset,
                "limit": limit,
                "records": []
            }

    async def preview_from_minio(
        self,
        file_id: UUID,
        limit: int = 10
    ) -> Optional[Dict[str, Any]]:
        """
        Get file preview directly from MinIO (raw file content).

        This method reads first N lines from the file in MinIO without
        relying on OpenSearch. Useful when file is not yet parsed or
        OpenSearch data is unreliable.

        Args:
            file_id: UUID of the file
            limit: Number of rows to preview (default: 10, max: 50)

        Returns:
            Dict with file info and raw preview records, or None if file not found
        """
        # Limit preview to max 50 rows
        preview_limit = min(limit, 50)

        # Get file info from DB
        file_info = await self.get_file_by_id(file_id)
        if not file_info:
            return None

        # Check if file is available in MinIO
        if not file_info.get('file_available', True):
            logger.warning(f"File {file_id} is not available in MinIO (deleted)")
            return None

        try:
            from services.s3_storage import S3Storage

            s3_storage = S3Storage()

            # Download first N lines from MinIO
            lines = await s3_storage.download_file_lines(
                s3_key=file_info['s3_key'],
                max_lines=preview_limit + 10  # Extra lines in case of headers/comments
            )

            if not lines:
                logger.warning(f"File {file_id} has no content")
                return {
                    "file_id": file_id,
                    "file_name": file_info['file_name'],
                    "file_description": file_info.get('file_description'),
                    "total_rows": 0,
                    "preview_records": [],
                    "preview_limit": preview_limit,
                    "source": "minio"
                }

            # Parse lines into structured data based on file type
            file_type = file_info.get('file_type', 'txt')
            records = await self._parse_preview_lines(lines, file_type, preview_limit)

            return {
                "file_id": file_id,
                "file_name": file_info['file_name'],
                "file_description": file_info.get('file_description'),
                "total_rows": file_info.get('total_rows', len(records)),
                "preview_records": records,
                "preview_limit": preview_limit,
                "source": "minio"  # Indicator that data comes from MinIO
            }

        except Exception as e:
            logger.error(f"Error reading file {file_id} from MinIO: {e}", exc_info=True)
            raise

    async def _parse_preview_lines(
        self,
        lines: list[str],
        file_type: str,
        limit: int
    ) -> list[Dict[str, Any]]:
        """
        Parse raw lines into structured records based on file type.

        Args:
            lines: Raw lines from file
            file_type: File type (csv, txt, json, etc.)
            limit: Maximum number of records to return

        Returns:
            List of dictionaries representing records
        """
        import csv
        import json
        from io import StringIO

        records = []

        # Remove empty lines and comments
        data_lines = [
            line.strip() for line in lines
            if line.strip() and not line.strip().startswith('#')
        ]

        if not data_lines:
            return []

        try:
            if file_type == 'csv':
                # Parse as CSV — auto-detect delimiter (`;` is common in Russian CSVs)
                csv_content = '\n'.join(data_lines)
                try:
                    dialect = csv.Sniffer().sniff(data_lines[0], delimiters=',;\t|')
                    delimiter = dialect.delimiter
                except csv.Error:
                    delimiter = ';' if ';' in data_lines[0] else ','

                # Определяем, есть ли заголовок в первой строке.
                # Veto: если любое поле первой строки похоже на email или телефон —
                # это данные, а не заголовок. Обратная совместимость: файлы с настоящими
                # заголовками (Number;FullName;Phone) продолжают работать как раньше.
                import re as _re
                first_fields = next(csv.reader([data_lines[0]], delimiter=delimiter), [])
                has_header = True
                for field in first_fields:
                    field = field.strip()
                    if '@' in field and '.' in field:
                        has_header = False
                        break
                    digits_only = _re.sub(r'[^\d]', '', field)
                    if len(digits_only) >= 10:
                        has_header = False
                        break

                if has_header:
                    csv_reader = csv.DictReader(StringIO(csv_content), delimiter=delimiter)
                    for i, row in enumerate(csv_reader):
                        if i >= limit:
                            break
                        records.append(dict(row))
                else:
                    # Файл без заголовков: генерируем имена колонок col_1, col_2, ...
                    col_count = len(first_fields)
                    fieldnames = [f"col_{i + 1}" for i in range(col_count)]
                    csv_reader = csv.DictReader(
                        StringIO(csv_content), fieldnames=fieldnames, delimiter=delimiter
                    )
                    for i, row in enumerate(csv_reader):
                        if i >= limit:
                            break
                        records.append(dict(row))

            elif file_type == 'json':
                # Parse as JSON (line-delimited or array)
                for i, line in enumerate(data_lines[:limit]):
                    try:
                        record = json.loads(line)
                        records.append(record if isinstance(record, dict) else {"value": record})
                    except (json.JSONDecodeError, ValueError):
                        continue

            elif file_type == 'txt':
                # Parse as TXT with quoted CSV detection
                # Check if it looks like quoted CSV
                first_line = data_lines[0]
                if "'" in first_line or '"' in first_line:
                    # Try to parse as quoted CSV with space separator
                    try:
                        import shlex
                        for i, line in enumerate(data_lines[:limit]):
                            try:
                                # shlex.split() handles quoted strings
                                parts = shlex.split(line)
                                # Create dict with field_0, field_1, etc.
                                record = {f"field_{idx}": value for idx, value in enumerate(parts)}
                                records.append(record)
                            except ValueError:
                                # Fallback: just split by spaces
                                parts = line.split()
                                record = {f"field_{idx}": value for idx, value in enumerate(parts)}
                                records.append(record)
                    except Exception:
                        # Last resort: raw lines
                        records = [{"line": line} for line in data_lines[:limit]]
                else:
                    # Regular text - return as lines
                    records = [{"line": line} for line in data_lines[:limit]]

            else:
                # Unknown type - return as raw lines
                records = [{"line": line} for line in data_lines[:limit]]

        except Exception as e:
            logger.error(f"Error parsing preview lines: {e}", exc_info=True)
            # Fallback: return raw lines
            records = [{"line": line} for line in data_lines[:limit]]

        return records

    async def preview_excel_from_minio(
        self,
        file_id: UUID,
        limit: int = 10
    ) -> Optional[Dict[str, Any]]:
        """
        Preview Excel file directly from MinIO (raw cell values).

        Downloads the Excel file bytes and reads with pandas, returning
        raw column names and cell values without any column detection or
        person_data mapping.

        Args:
            file_id: UUID of the file
            limit: Number of rows to preview (default: 10, max: 50)

        Returns:
            Dict with file info and raw preview records, or None if file not found
        """
        preview_limit = min(limit, 50)

        file_info = await self.get_file_by_id(file_id)
        if not file_info:
            return None

        if not file_info.get('file_available', True):
            logger.warning(f"File {file_id} is not available in MinIO (deleted)")
            return None

        try:
            from services.s3_storage import S3Storage
            from io import BytesIO
            import pandas as pd

            s3_storage = S3Storage()

            # Download Excel bytes from MinIO
            file_bytes = await s3_storage.download_file_bytes(
                s3_key=file_info['s3_key'],
                max_bytes=10 * 1024 * 1024  # 10 MB limit for preview
            )

            if not file_bytes:
                logger.warning(f"File {file_id} has no content in MinIO")
                return {
                    "file_id": file_id,
                    "file_name": file_info['file_name'],
                    "file_description": file_info.get('file_description'),
                    "total_rows": 0,
                    "preview_records": [],
                    "preview_limit": preview_limit,
                    "source": "minio"
                }

            # Read Excel with pandas — raw data, all columns as strings
            # Determine engine from actual file extension (file_type may be generic 'excel')
            file_ext = Path(file_info.get('file_name', '')).suffix.lower()
            file_type = file_info.get('file_type', '').lower()
            engine = None
            if file_type == 'xls' or file_ext == '.xls':
                engine = 'xlrd'
            elif file_type == 'xlsb' or file_ext == '.xlsb':
                engine = 'pyxlsb'

            read_kwargs = {
                "dtype": str,
                "nrows": preview_limit,
            }
            if engine:
                read_kwargs["engine"] = engine

            try:
                df = pd.read_excel(BytesIO(file_bytes), **read_kwargs)
            except Exception:
                # File extension may not match actual format (e.g. HTML saved as .xls)
                try:
                    dfs = pd.read_html(BytesIO(file_bytes), dtype=str)
                    df = dfs[0].head(preview_limit) if dfs else pd.DataFrame()
                except Exception:
                    raise

            # Convert NaN to None for clean JSON
            df = df.where(df.notna(), None)

            # Convert to list of dicts with original column names
            records = []
            for _, row in df.iterrows():
                record = {}
                for col in df.columns:
                    val = row[col]
                    record[str(col)] = val
                records.append(record)

            logger.info(f"Excel preview from MinIO successful for file {file_id}: {len(records)} rows")

            return {
                "file_id": file_id,
                "file_name": file_info['file_name'],
                "file_description": file_info.get('file_description'),
                "total_rows": file_info.get('total_rows', len(records)),
                "preview_records": records,
                "preview_limit": preview_limit,
                "source": "minio"
            }

        except Exception as e:
            logger.error(f"Error reading Excel file {file_id} from MinIO: {e}", exc_info=True)
            raise

    async def get_file_preview(
        self,
        file_id: UUID,
        limit: int = 10
    ) -> Optional[Dict[str, Any]]:
        """
        Get first N rows from file for structure preview.

        Priority:
        1. MinIO (if file_available = TRUE) - fast, reliable, shows raw data
        2. OpenSearch (if opensearch_verified = TRUE) - parsed data with field mapping
        3. Error (file not available)

        Args:
            file_id: UUID of the file
            limit: Number of rows to preview (default: 10, max: 50)

        Returns:
            Dict with file info and preview records, or None if file not found
        """
        # Limit preview to max 50 rows
        preview_limit = min(limit, 50)

        # Get file info from DB to check availability flags
        file_info = await self.get_file_by_id(file_id)
        if not file_info:
            return None

        # Binary file types that cannot be previewed as text lines from MinIO
        # PDF still needs OpenSearch; Excel is handled separately via preview_excel_from_minio
        binary_file_types = {'pdf'}
        excel_file_types = {'xlsx', 'xls', 'xlsb', 'excel'}
        file_type = file_info.get('file_type', '').lower()

        # Priority 0: Excel files — preview directly from MinIO via pandas
        if file_type in excel_file_types and file_info.get('file_available', True):
            try:
                logger.info(f"Attempting Excel MinIO preview for file {file_id}")
                excel_preview = await self.preview_excel_from_minio(file_id, preview_limit)
                if excel_preview and excel_preview.get('preview_records'):
                    logger.info(f"Excel MinIO preview successful for file {file_id}")
                    return excel_preview
                else:
                    logger.warning(f"Excel MinIO preview returned empty data for file {file_id}")
            except Exception as e:
                logger.warning(f"Excel MinIO preview failed for file {file_id}: {e}, falling back to OpenSearch")

        # Priority 1: MinIO text preview (if file available in storage AND not binary)
        if file_info.get('file_available', True) and file_type not in binary_file_types and file_type not in excel_file_types:
            try:
                logger.info(f"Attempting MinIO preview for file {file_id}")
                minio_preview = await self.preview_from_minio(file_id, preview_limit)
                if minio_preview and minio_preview.get('preview_records'):
                    logger.info(f"MinIO preview successful for file {file_id}")
                    return minio_preview
                else:
                    logger.warning(f"MinIO preview returned empty data for file {file_id}")
            except Exception as e:
                logger.warning(f"MinIO preview failed for file {file_id}: {e}, falling back to OpenSearch")
        elif file_type in binary_file_types:
            logger.info(f"File {file_id} is binary type ({file_type}), skipping MinIO text preview")

        # Priority 2: OpenSearch (if data verified in index)
        if file_info.get('opensearch_verified', False):
            logger.info(f"Attempting OpenSearch preview for file {file_id}")
            try:
                # Get file content from OpenSearch
                content = await self.get_file_content(
                    file_id=file_id,
                    limit=preview_limit,
                    offset=0
                )

                if not content or not content.get("records"):
                    logger.warning(f"OpenSearch returned no records for file {file_id}")
                    return None

                # Apply field mappings to make records readable
                from services.field_mapping_service import FieldMappingService

                mapping_service = FieldMappingService(self.db)
                mappings = await mapping_service.get_mappings_for_file(file_id)

                # Create display_name mapping
                display_names = {
                    m["original_field_name"]: m["display_name"]
                    for m in mappings
                }

                # Transform records with readable field names
                readable_records = []
                for record in content["records"]:
                    readable_record = {}
                    for key, value in record.items():
                        # Use display_name if available, otherwise use original key
                        display_key = display_names.get(key, key)
                        readable_record[display_key] = value
                    readable_records.append(readable_record)

                logger.info(f"OpenSearch preview successful for file {file_id}")
                return {
                    "file_id": file_id,
                    "file_name": content["file_name"],
                    "file_description": content.get("file_description"),
                    "total_rows": content["total_records"],
                    "preview_records": readable_records,
                    "preview_limit": preview_limit,
                    "source": "opensearch"
                }
            except Exception as e:
                logger.error(f"OpenSearch preview failed for file {file_id}: {e}", exc_info=True)
                return None

        # Priority 3: File not available in either source
        logger.warning(f"File {file_id} not available in MinIO or OpenSearch")
        return {
            "file_id": file_id,
            "file_name": file_info["file_name"],
            "file_description": file_info.get("file_description"),
            "total_rows": 0,
            "preview_records": [],
            "preview_limit": preview_limit,
            "error": "File preview not available - file is being processed or was deleted"
        }

    async def delete_file(self, file_id: UUID) -> bool:
        """
        Delete a file record from PostgreSQL and all its documents from OpenSearch.
        Note: This doesn't delete the actual file from S3.

        Args:
            file_id: UUID of the file

        Returns:
            True if deleted successfully, False if file not found
        """
        query = """
            DELETE FROM raw_files
            WHERE id = :file_id
        """

        result = await self.db.execute(text(query), {"file_id": str(file_id)})
        await self.db.commit()

        if result.rowcount == 0:
            logger.warning(f"File not found for deletion: {file_id}")
            return False

        logger.info(f"Deleted file record: {file_id}")

        # Delete all parsed_files documents for this file from OpenSearch
        await self._delete_opensearch_documents(str(file_id))

        return True

    async def _delete_opensearch_documents(self, file_id: str) -> None:
        """Delete all parsed_files_* documents for a given raw_file_id from OpenSearch."""
        from services.opensearch_client import get_opensearch_client
        client = get_opensearch_client()
        try:
            resp = await client.delete_by_query(
                index="parsed_files*",
                body={"query": {"term": {"raw_file_id": file_id}}},
                params={"conflicts": "proceed", "refresh": "true"},
            )
            deleted = resp.get("deleted", 0)
            logger.info(f"[OS] Deleted {deleted} parsed_files documents for file {file_id}")
        except Exception as e:
            logger.error(f"[OS] Failed to delete OpenSearch documents for file {file_id}: {e}", exc_info=True)
        finally:
            await client.close()

    async def get_file_statistics(self) -> Dict[str, Any]:
        """
        Get overall file statistics.

        Returns:
            Dict with statistics
        """
        query = """
            SELECT
                COUNT(*) as total_files,
                SUM(file_size) as total_size,
                COUNT(*) FILTER (WHERE processing_status = 'uploaded') as uploaded,
                COUNT(*) FILTER (WHERE processing_status = 'extracting') as extracting,
                COUNT(*) FILTER (WHERE processing_status = 'extracted') as extracted,
                COUNT(*) FILTER (WHERE processing_status = 'failed') as failed,
                COUNT(*) FILTER (WHERE processing_status = 'reprocessing') as reprocessing,
                SUM(total_rows) as total_rows,
                SUM(extracted_entities) as total_entities
            FROM raw_files
        """

        result = await self.db.execute(text(query))
        row = result.fetchone()

        if not row:
            return {}

        stats = dict(row._mapping)
        logger.info(f"Retrieved file statistics: {stats.get('total_files', 0)} files")

        return stats

    async def get_all_groups(self, user_id: Optional[int] = None) -> List[Dict[str, Any]]:
        """
        Get all file groups with total file counts.

        Args:
            user_id: Filter by uploaded_by_user_id (for user-specific files, None for admin)

        Returns:
            List of groups with name and total count.
            "Без группы" (NULL file_group) is always first, rest sorted alphabetically.
        """
        # Build WHERE condition for user filtering
        where_clause = ""
        params = {}
        if user_id:
            where_clause = "WHERE uploaded_by_user_id = :user_id"
            params["user_id"] = user_id

        query = f"""
            SELECT
                COALESCE(file_group, 'Без группы') as name,
                COUNT(*) as total
            FROM raw_files
            {where_clause}
            GROUP BY file_group
            ORDER BY
                CASE WHEN file_group IS NULL THEN 0 ELSE 1 END,
                file_group ASC
        """

        result = await self.db.execute(text(query), params)
        groups = [dict(row._mapping) for row in result.fetchall()]

        logger.info(f"Retrieved {len(groups)} file groups")
        return groups

    async def get_files_by_group(
        self,
        group: str,
        page: int = 1,
        page_size: int = 20,
        sort_order: str = "newest",
        user_id: Optional[int] = None
    ) -> Tuple[List[Dict[str, Any]], int]:
        """
        Get paginated list of files for a specific group.

        Args:
            group: Group name ("Без группы" means file_group IS NULL)
            page: Page number (1-based)
            page_size: Number of files per page
            sort_order: Sort order by date - "newest" (default) or "oldest"
            user_id: Filter by uploaded_by_user_id (for user-specific files, None for admin)

        Returns:
            Tuple of (files_list, total_count)
        """
        # Build WHERE conditions
        where_conditions = []
        params = {}

        # Handle "Без группы" as NULL
        if group == "Без группы":
            where_conditions.append("file_group IS NULL")
        else:
            where_conditions.append("file_group = :group")
            params["group"] = group

        if user_id:
            where_conditions.append("uploaded_by_user_id = :user_id")
            params["user_id"] = user_id

        where_clause = "WHERE " + " AND ".join(where_conditions)

        # Get total count
        count_query = f"""
            SELECT COUNT(*)
            FROM raw_files
            {where_clause}
        """

        result = await self.db.execute(text(count_query), params)
        total_count = result.scalar() or 0

        # Calculate offset
        offset = (page - 1) * page_size

        # Determine sort direction
        order_direction = "ASC" if sort_order == "oldest" else "DESC"

        # Get paginated files
        files_query = f"""
            SELECT
                id,
                file_name,
                file_description,
                COALESCE(file_description, file_name) as display_name,
                file_size,
                file_type,
                processing_status,
                upload_date,
                uploaded_by_user_id,
                processing_started_at,
                processing_completed_at,
                total_rows,
                valid_rows,
                invalid_rows,
                extracted_entities,
                error_message,
                error_code,
                quality_score,
                needs_review,
                s3_bucket,
                s3_key,
                file_group,
                created_at,
                updated_at
            FROM raw_files
            {where_clause}
            ORDER BY created_at {order_direction}
            LIMIT :limit OFFSET :offset
        """

        params["limit"] = page_size
        params["offset"] = offset

        result = await self.db.execute(text(files_query), params)
        files = [dict(row._mapping) for row in result.fetchall()]

        logger.info(f"Retrieved {len(files)} files for group '{group}' (page {page}, total {total_count})")

        return files, total_count

    async def verify_opensearch_data(self, file_id: UUID) -> bool:
        """
        Verify that file data exists in OpenSearch after parsing.

        This should be called after file parsing is complete to ensure
        data was successfully indexed. Updates opensearch_verified flag.

        Args:
            file_id: UUID of the file to verify

        Returns:
            True if data found in OpenSearch, False otherwise
        """
        try:
            from services.opensearch_client import get_file_records

            # Query OpenSearch for records with this file_id
            opensearch_result = await get_file_records(
                file_id=str(file_id),
                limit=1,  # Just need to know if records exist
                offset=0
            )

            records_found = opensearch_result.get("total", 0)

            if records_found > 0:
                # Data found in OpenSearch - mark as verified
                logger.info(f"OpenSearch verification successful for file {file_id}: {records_found} records found")

                update_query = """
                    UPDATE raw_files
                    SET opensearch_verified = TRUE,
                        updated_at = NOW()
                    WHERE id = :file_id
                """

                await self.db.execute(
                    text(update_query),
                    {"file_id": str(file_id)}
                )
                await self.db.commit()

                return True
            else:
                # No data found in OpenSearch
                logger.warning(f"OpenSearch verification failed for file {file_id}: no records found")

                update_query = """
                    UPDATE raw_files
                    SET opensearch_verified = FALSE,
                        updated_at = NOW()
                    WHERE id = :file_id
                """

                await self.db.execute(
                    text(update_query),
                    {"file_id": str(file_id)}
                )
                await self.db.commit()

                return False

        except Exception as e:
            logger.error(f"Error verifying OpenSearch data for file {file_id}: {e}", exc_info=True)
            # On error, mark as not verified
            try:
                update_query = """
                    UPDATE raw_files
                    SET opensearch_verified = FALSE,
                        updated_at = NOW()
                    WHERE id = :file_id
                """

                await self.db.execute(
                    text(update_query),
                    {"file_id": str(file_id)}
                )
                await self.db.commit()
            except Exception:
                pass

            return False
