"""
Dataset Linker — Auto-detection of linking columns and merge of multi-file datasets.

When a dataset consists of multiple files sharing a common ID column (e.g. client_id),
this module detects the linking column automatically and merges records across files
into unified entities.
"""
import asyncio
import hashlib
import logging
import os
import re
from collections import defaultdict
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from opensearchpy import AsyncOpenSearch

logger = logging.getLogger(__name__)

OPENSEARCH_HOST = os.getenv("OPENSEARCH_HOST", "opensearch")
OPENSEARCH_PORT = int(os.getenv("OPENSEARCH_PORT", 9200))
PARSED_FILES_INDEX = "parsed_files_*"


def _get_client() -> AsyncOpenSearch:
    return AsyncOpenSearch(
        hosts=[{"host": OPENSEARCH_HOST, "port": OPENSEARCH_PORT}],
        use_ssl=False,
        verify_certs=False,
        timeout=120,
        max_retries=3,
        retry_on_timeout=True,
    )


# ---------------------------------------------------------------------------
# Linking column auto-detection
# ---------------------------------------------------------------------------

async def detect_linking_column(
    file_ids: List[str],
    client: AsyncOpenSearch = None,
) -> List[Dict[str, Any]]:
    """
    Detect candidate linking columns across multiple files.

    Algorithm:
      1. For each file: sample up to 200 records from parsed_files.
      2. Collect candidate fields:
         a. 'linking_id' (if parser detected an 'id' column) — top priority
         b. Keys in additional_data containing 'id', 'code', etc.
      3. For each candidate: extract ALL unique values from each file.
      4. Compute overlap_ratio = |intersection| / |min(set1, set2)|
      5. Filter out phone/email/date patterns.
      6. Rank by overlap_ratio.

    Returns a list of candidates sorted by confidence:
      [{"name": str, "confidence": float, "overlap_ratio": float,
        "sample_values": list, "per_file_names": {file_id: field_name}}]
    """
    own_client = client is None
    if own_client:
        client = _get_client()

    try:
        # Step 1: sample records per file
        file_samples: Dict[str, List[Dict]] = {}
        for fid in file_ids:
            records = await _sample_records(client, fid, sample_size=200)
            if records:
                file_samples[fid] = records

        if len(file_samples) < 2:
            logger.warning("[LINKER] Need at least 2 files with data for linking detection")
            return []

        # Step 2: collect candidate fields per file
        # candidate_name -> {file_id: set(values)}
        candidates: Dict[str, Dict[str, set]] = defaultdict(lambda: defaultdict(set))
        # Track the actual field name used per file (may differ)
        candidate_field_names: Dict[str, Dict[str, str]] = defaultdict(dict)

        for fid, records in file_samples.items():
            # a. linking_id field (top priority — backward compat)
            linking_vals = set()
            for rec in records:
                lid = rec.get("linking_id")
                if lid and str(lid).strip():
                    linking_vals.add(str(lid).strip())
            if linking_vals:
                candidates["linking_id"][fid] = linking_vals
                candidate_field_names["linking_id"][fid] = "linking_id"

            # a2. linking_ids array (новый формат: "column_name:value")
            # Разбиваем по имени колонки для поиска пересечений
            linking_ids_by_col: Dict[str, set] = defaultdict(set)
            for rec in records:
                for lid_entry in (rec.get("linking_ids") or []):
                    if ':' in str(lid_entry):
                        col_name, val = str(lid_entry).split(':', 1)
                        linking_ids_by_col[col_name].add(val.strip())
            for col_name, vals in linking_ids_by_col.items():
                cand_key = f"linking_ids:{col_name}"
                candidates[cand_key][fid] = vals
                candidate_field_names[cand_key][fid] = col_name

            # b. additional_data keys containing id-like names
            id_keywords = ['id', 'код', 'code', 'key', 'номер', 'number', 'uid', 'identifier']
            # Exclude patterns that look like known types
            exclude_patterns = re.compile(
                r'(phone|email|snils|ipn|inn|телефон|почта|дата|date|birthday|address)',
                re.IGNORECASE
            )

            for rec in records:
                additional = rec.get("additional_data", {})
                if not isinstance(additional, dict):
                    continue
                for key, value in additional.items():
                    key_lower = str(key).lower().strip()
                    if exclude_patterns.search(key_lower):
                        continue
                    if any(kw in key_lower for kw in id_keywords):
                        val = str(value).strip() if value else ""
                        if val and len(val) < 128:
                            candidates[f"additional:{key}"][fid].add(val)
                            candidate_field_names[f"additional:{key}"][fid] = key

        # Step 3: compute overlap for candidates present in 2+ files
        results = []
        for cand_name, file_values in candidates.items():
            if len(file_values) < 2:
                continue

            # Take the first two files that have this candidate
            fids_with_data = list(file_values.keys())
            set1 = file_values[fids_with_data[0]]
            set2 = file_values[fids_with_data[1]]

            if not set1 or not set2:
                continue

            intersection = set1 & set2
            min_size = min(len(set1), len(set2))
            overlap_ratio = len(intersection) / min_size if min_size > 0 else 0.0

            # Filter out values that look like phones/emails/dates
            phone_pat = re.compile(r'^[\+\d][\d\(\)\-\s\u2010-\u2015\u2212]{6,}$')
            email_pat = re.compile(r'[\w\.-]+@[\w\.-]+\.\w+')
            sample_vals = list(intersection)[:5] if intersection else list(set1)[:5]

            is_phone_like = sum(1 for v in sample_vals if phone_pat.match(v)) > len(sample_vals) * 0.5
            is_email_like = sum(1 for v in sample_vals if email_pat.match(v)) > len(sample_vals) * 0.5
            if is_phone_like or is_email_like:
                continue

            # Confidence scoring
            if overlap_ratio > 0.3:
                confidence = min(1.0, overlap_ratio + 0.2)
            elif overlap_ratio > 0.1:
                confidence = overlap_ratio
            else:
                confidence = overlap_ratio * 0.5

            # Boost linking_id / linking_ids candidates
            if cand_name == "linking_id" or cand_name.startswith("linking_ids:"):
                confidence = min(1.0, confidence + 0.3)

            results.append({
                "name": cand_name,
                "confidence": round(confidence, 3),
                "overlap_ratio": round(overlap_ratio, 3),
                "sample_values": sample_vals,
                "per_file_names": candidate_field_names.get(cand_name, {}),
                "files_with_data": len(file_values),
                "intersection_size": len(intersection),
            })

        results.sort(key=lambda x: x["confidence"], reverse=True)
        return results

    finally:
        if own_client:
            await client.close()


async def _sample_records(
    client: AsyncOpenSearch, raw_file_id: str, sample_size: int = 200
) -> List[Dict]:
    """Sample records from parsed_files for a given raw_file_id."""
    try:
        response = await client.search(
            index=PARSED_FILES_INDEX,
            body={
                "query": {
                    "bool": {
                        "should": [
                            {"term": {"raw_file_id": raw_file_id}},
                            {"term": {"raw_file_id.keyword": raw_file_id}},
                        ],
                        "minimum_should_match": 1
                    }
                },
                "size": sample_size,
            },
        )
        return [hit["_source"] for hit in response["hits"]["hits"]]
    except Exception as e:
        logger.warning(f"[LINKER] Failed to sample records for {raw_file_id}: {e}")
        return []


# ---------------------------------------------------------------------------
# Merge logic
# ---------------------------------------------------------------------------

async def merge_dataset_records(
    dataset_id: str,
    file_ids: List[str],
    linking_column: str,
    per_file_linking_names: Dict[str, str] = None,
    client: AsyncOpenSearch = None,
    batch_size: int = 1000,
) -> Dict[str, Any]:
    """
    Merge records across files by linking_id, create entities.

    Args:
        dataset_id: UUID of the dataset
        file_ids: list of raw_file_id UUIDs
        linking_column: the canonical linking column name (e.g. "linking_id" or "additional:client_id")
        per_file_linking_names: {file_id: actual_field_name_in_that_file}
        batch_size: number of linking IDs to process per batch

    Returns:
        Dict with merge statistics:
        {
            "merged_entities": int,
            "unlinked_rows": int,
            "unique_linking_ids": int,
            "entity_ids": list[str],
        }
    """
    own_client = client is None
    if own_client:
        client = _get_client()

    per_file_linking_names = per_file_linking_names or {}

    try:
        # Step 1: Scroll all records grouped by linking_id
        # linking_id_value -> list of records (from all files)
        linking_groups: Dict[str, List[Dict]] = defaultdict(list)
        unlinked_rows = 0

        for fid in file_ids:
            scroll_id = None
            try:
                query = {
                    "query": {
                        "bool": {
                            "should": [
                                {"term": {"raw_file_id": fid}},
                                {"term": {"raw_file_id.keyword": fid}},
                            ],
                            "minimum_should_match": 1
                        }
                    },
                    "size": batch_size,
                }

                response = await client.search(
                    index=PARSED_FILES_INDEX, body=query, scroll="5m"
                )
                scroll_id = response.get("_scroll_id")
                hits = response["hits"]["hits"]

                while hits:
                    for hit in hits:
                        record = hit["_source"]
                        lid = _extract_linking_value(record, linking_column, per_file_linking_names.get(fid))

                        if lid:
                            record["_source_file_id"] = fid
                            linking_groups[lid].append(record)
                        else:
                            unlinked_rows += 1

                    if scroll_id:
                        response = await client.scroll(scroll_id=scroll_id, scroll="5m")
                        scroll_id = response.get("_scroll_id")
                        hits = response["hits"]["hits"]
                    else:
                        break

                if scroll_id:
                    await client.clear_scroll(scroll_id=scroll_id)

            except Exception as e:
                logger.error(f"[LINKER] Error scrolling file {fid}: {e}", exc_info=True)
                if scroll_id:
                    try:
                        await client.clear_scroll(scroll_id=scroll_id)
                    except Exception:
                        pass

        logger.info(
            f"[LINKER] Collected {len(linking_groups)} unique linking IDs, "
            f"{unlinked_rows} unlinked rows"
        )

        # Step 2: Merge records with same linking_id & create entities
        from entity_extractor import EntityExtractor
        extractor = EntityExtractor()

        entities = []
        current_time = datetime.utcnow()
        entity_ids = []

        for lid, records in linking_groups.items():
            if len(records) < 1:
                continue

            merged = _merge_records(records)
            merged["dataset_id"] = dataset_id

            try:
                entity_id = extractor._generate_entity_id(merged)
            except ValueError:
                # Not enough data for entity ID even after merge
                unlinked_rows += len(records)
                continue

            # Use _array_values for multi-value fields (all merged values, not just first)
            array_vals = merged.get("_array_values", {})

            entity = {
                "entity_id": entity_id,
                "entity_type": "person",
                "first_name": merged.get("first_name"),
                "last_name": merged.get("last_name"),
                "middle_name": merged.get("middle_name"),
                "age": merged.get("age"),
                "gender": merged.get("gender"),
                "emails": array_vals.get("email") or _to_list(merged.get("email")),
                "phones": array_vals.get("phone") or _to_list(merged.get("phone")),
                "snils": array_vals.get("snils") or _to_list(merged.get("snils")),
                "ipn": array_vals.get("ipn") or _to_list(merged.get("ipn")),
                "birthdays": array_vals.get("birthday") or _to_list(merged.get("birthday")),
                "addresses": array_vals.get("address") or _to_list(merged.get("address")),
                "cities": array_vals.get("city") or _to_list(merged.get("city")),
                "additional_data": merged.get("additional_data", {}),
                "source_files": [
                    {
                        "raw_file_id": rec.get("_source_file_id", rec.get("raw_file_id", "")),
                        "file_name": "dataset_merge",
                        "upload_date": current_time,
                        "row_number": idx,
                    }
                    for idx, rec in enumerate(records)
                ],
                "first_seen": current_time,
                "last_updated": current_time,
                "total_sources": len(records),
            }
            entities.append(entity)
            entity_ids.append(entity_id)

        # Step 3: Upsert entities
        upserted = 0
        if entities:
            upserted = await extractor.upsert_entities(entities, batch_size=500)
            logger.info(f"[LINKER] Upserted {upserted} merged entities")

        await extractor.close()

        return {
            "merged_entities": upserted,
            "unlinked_rows": unlinked_rows,
            "unique_linking_ids": len(linking_groups),
            "entity_ids": entity_ids[:100],  # Cap for response size
        }

    finally:
        if own_client:
            await client.close()


def _extract_linking_value(
    record: Dict[str, Any],
    linking_column: str,
    file_specific_name: str = None,
) -> Optional[str]:
    """Extract the linking value from a record based on the linking column config."""
    # Try direct linking_id field first
    if linking_column == "linking_id":
        val = record.get("linking_id")
        if val and str(val).strip():
            return str(val).strip()

    # Try linking_ids array (new format: "column_name:value")
    if linking_column.startswith("linking_ids:"):
        target_col = linking_column.split(":", 1)[1]
        for entry in (record.get("linking_ids") or []):
            if ':' in str(entry):
                col_name, val = str(entry).split(':', 1)
                if col_name == target_col and val.strip():
                    return val.strip()

    # Try additional_data with canonical name
    if linking_column.startswith("additional:"):
        key = linking_column.split(":", 1)[1]
        additional = record.get("additional_data", {})
        if isinstance(additional, dict):
            val = additional.get(key)
            if val and str(val).strip():
                return str(val).strip()

    # Try file-specific name in additional_data
    if file_specific_name:
        additional = record.get("additional_data", {})
        if isinstance(additional, dict):
            val = additional.get(file_specific_name)
            if val and str(val).strip():
                return str(val).strip()

        # Also try as a top-level field
        val = record.get(file_specific_name)
        if val and str(val).strip():
            return str(val).strip()

    return None


def _merge_records(records: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Merge multiple records (from different files) into a single unified record.

    Strategy:
    - Simple fields: take first non-empty value
    - additional_data: merge all keys
    """
    merged: Dict[str, Any] = {}
    merged_additional: Dict[str, Any] = {}

    simple_fields = [
        "first_name", "last_name", "middle_name", "email", "phone",
        "age", "gender", "snils", "ipn", "birthday", "address", "city",
    ]

    # Collect all values for array dedup
    array_values: Dict[str, set] = defaultdict(set)

    for rec in records:
        for field in simple_fields:
            val = rec.get(field)
            if val and str(val).strip():
                val_str = str(val).strip()
                if field not in merged or not merged[field]:
                    merged[field] = val_str
                # Also collect for potential array fields
                if field in ("email", "phone", "snils", "ipn", "birthday", "address", "city"):
                    array_values[field].add(val_str)

        # Merge additional_data
        additional = rec.get("additional_data", {})
        if isinstance(additional, dict):
            for k, v in additional.items():
                if k not in merged_additional or not merged_additional[k]:
                    merged_additional[k] = v

    merged["additional_data"] = merged_additional
    # Store array values for multi-value fields
    merged["_array_values"] = {k: list(v) for k, v in array_values.items()}

    return merged


def _to_list(value) -> List[str]:
    """Convert a value to a list, filtering None/empty."""
    if value is None:
        return []
    if isinstance(value, list):
        return [v for v in value if v and str(v).strip()]
    val = str(value).strip()
    return [val] if val else []
