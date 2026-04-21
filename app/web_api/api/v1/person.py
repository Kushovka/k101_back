"""
Person export endpoint: GET /api/v1/person/{entity_id}/export
Flow: cascade search → Ollama dossier → PDF/TXT file download.
"""
import logging
from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import Response
from sqlalchemy.ext.asyncio import AsyncSession

from dependencies import get_db_session, get_current_active_user
from models import WebUser
from services import SearchService, DossierService, UserService, ExportService
from services import dossier_cache
from config import settings
import httpx

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/person", tags=["Person"])


async def _fetch_person_data(entity_id: str) -> dict | None:
    """
    Fetch full merged person data by entity_id.
    1. Cascade search (preferred — returns all emails/phones/addresses merged).
    2. Fallback: search_by_person_id.
    """
    cascade_url = f"{settings.gateway_url}/cascade/search"
    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(
                cascade_url,
                json={"person_id": entity_id, "cascade_mode": "quick"},
            )
            resp.raise_for_status()
            raw = resp.json()
            if raw.get("success") and raw.get("result", {}).get("entity"):
                entity = raw["result"]["entity"]
                logger.info(
                    f"[EXPORT] Cascade data for {entity_id}: "
                    f"emails={len(entity.get('emails', []))}, "
                    f"phones={len(entity.get('phones', []))}, "
                    f"sources={entity.get('total_sources', 0)}"
                )
                return entity
    except Exception as e:
        logger.warning(f"[EXPORT] Cascade search failed for {entity_id}: {e}")

    # Fallback
    try:
        search_service = SearchService()
        gw_response = await search_service.search_by_person_id(person_id=entity_id)
        results = gw_response.get("results", [])
        if results:
            first = results[0]
            return first.get("_source") or first.get("source") or first
    except Exception as e:
        logger.warning(f"[EXPORT] Fallback search failed for {entity_id}: {e}")

    return None


@router.get(
    "/{entity_id}/export",
    summary="Export AI dossier as file",
    description=(
        "Fetch full merged data via cascade search, generate an AI dossier via Ollama, "
        "and return it as a downloadable **PDF**, **DOCX**, or **TXT** file."
    ),
)
async def export_person_dossier(
    entity_id: str,
    export_format: str = Query(
        ...,
        alias="format",
        description="Export format: 'pdf' or 'txt'",
    ),
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session),
):
    """
    Export AI-generated person dossier as a downloadable file.

    - **entity_id**: Person entity ID (SHA1 hash)
    - **format**: `pdf`, `docx`, or `txt`

    Steps:
    1. Cascade search → full merged entity data (all emails, phones, addresses, sources)
    2. Ollama LLM → AI-written dossier text based on that data
    3. Format → PDF or TXT file with AI text as body + sources appendix

    Cost: same as dossier generation. Requires authentication.
    """
    fmt = export_format.lower().strip()
    if fmt not in ("pdf", "txt", "docx"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid format. Supported values: 'pdf', 'txt', 'docx'.",
        )

    user_service = UserService(db)
    dossier_service = DossierService()

    # ── Balance check ─────────────────────────────────────────────────
    cost = DossierService.get_dossier_cost()
    can_proceed, error, request_id, _was_free, _free_remaining = await user_service.check_and_deduct_balance(
        user_id=current_user.id,
        cost=cost,
        request_type="dossier",
        search_query=entity_id,
    )
    if not can_proceed:
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail=error,
        )

    # ── Check disk cache ──────────────────────────────────────────────
    cached_content = dossier_cache.get_cached(entity_id, fmt)
    if cached_content:
        logger.info(
            f"[EXPORT] User '{current_user.username}' served cached dossier "
            f"for '{entity_id}' as {fmt.upper()}"
        )
        # Save snapshot so history download works even on cache hit
        if request_id:
            try:
                cached_text = dossier_cache.get_text(entity_id) or ""
                await UserService(db).update_request_snapshot(
                    request_id=request_id,
                    results_count=1,
                    result_snapshot={"person_id": entity_id, "dossier": cached_text},
                )
            except Exception:
                pass
        return _make_file_response(cached_content, fmt, entity_id)

    # ── Fetch full merged data via cascade search ─────────────────────
    person_data = await _fetch_person_data(entity_id)
    if not person_data:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Person with id '{entity_id}' not found.",
        )

    # ── Generate AI dossier via Ollama ────────────────────────────────
    try:
        dossier_text, generation_time = await dossier_service.generate_dossier(person_data)
        logger.info(
            f"[EXPORT] User '{current_user.username}' generated dossier "
            f"for '{entity_id}' in {generation_time:.1f}s, exporting as {fmt.upper()}"
        )
    except TimeoutError:
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail="Dossier generation timed out. Please try again.",
        )
    except Exception as e:
        logger.error(f"[EXPORT] Ollama dossier generation failed: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="AI dossier generation failed. Please try again later.",
        )

    # ── Cache dossier text and person_data for history download ───────
    dossier_cache.save_text(entity_id, dossier_text)
    dossier_cache.save_person_data(entity_id, person_data)

    # ── Save snapshot so the request is downloadable from history ─────
    if request_id:
        try:
            name_parts = [
                person_data.get("last_name"),
                person_data.get("first_name"),
                person_data.get("middle_name"),
            ]
            display_name = " ".join(p for p in name_parts if p)
            search_query_label = f"{display_name} ({entity_id[:8]})" if display_name else entity_id
            user_service2 = UserService(db)
            await user_service2.update_request_snapshot(
                request_id=request_id,
                results_count=1,
                result_snapshot={"person_id": entity_id, "dossier": dossier_text},
                search_query=search_query_label,
            )
        except Exception as snap_err:
            logger.warning(f"[EXPORT] Failed to save dossier snapshot for request {request_id}: {snap_err}")

    # ── Build file, save to cache, return ─────────────────────────────
    try:
        content = _build_export_file(fmt, entity_id, dossier_text, person_data)
        dossier_cache.save_to_cache(entity_id, fmt, content)
        return _make_file_response(content, fmt, entity_id)

    except ImportError as e:
        logger.error(f"[EXPORT] Missing PDF library: {e}")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="PDF generation library is not available. Please contact support.",
        )
    except Exception as e:
        logger.error(f"[EXPORT] File generation failed for '{entity_id}': {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Export file generation failed.",
        )


# ── Shared helpers ────────────────────────────────────────────────────────────

def _build_export_file(fmt: str, entity_id: str, dossier_text: str, person_data: dict) -> bytes:
    if fmt == "txt":
        return ExportService.generate_txt(entity_id, dossier_text, person_data)
    if fmt == "docx":
        return ExportService.generate_docx(entity_id, dossier_text, person_data)
    return ExportService.generate_pdf(entity_id, dossier_text, person_data)


_MEDIA_TYPES = {
    "pdf":  "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "txt":  "text/plain; charset=utf-8",
}


def _make_file_response(content: bytes, fmt: str, entity_id: str) -> Response:
    return Response(
        content=content,
        media_type=_MEDIA_TYPES[fmt],
        headers={"Content-Disposition": f'attachment; filename="dossier_{entity_id}.{fmt}"'},
    )


# ─────────────────────────── Reparse Sources ───────────────────────────────

import asyncio as _asyncio
from pydantic import BaseModel as _BaseModel, Field as _Field
from sqlalchemy import text as _text
from sqlalchemy.ext.asyncio import AsyncSession as _AsyncSession
from dependencies import get_db_session as _get_db_session
from dependencies import get_current_admin_user as _get_current_admin_user


class ReparseSourcesResponse(_BaseModel):
    entity_id: str
    total_sources: int = _Field(description="Total source files found for this entity")
    queued: int = _Field(description="Files successfully queued for reprocessing")
    skipped: int = _Field(description="Files skipped (currently extracting)")
    failed: int = _Field(description="Files that could not be queued")
    file_ids: list = _Field(description="List of raw_file_ids that were processed")


@router.post(
    "/{entity_id}/reparse-sources",
    response_model=ReparseSourcesResponse,
    summary="Reparse all source files for a person (admin only)",
    description=(
        "Find all source files linked to this entity via cascade search and requeue them all for reprocessing. "
        "Useful after parser improvements to refresh entity data. Admin only."
    ),
)
async def reparse_person_sources(
    entity_id: str,
    priority: int = Query(default=100, ge=1, le=999, description="Parsing priority: 1=highest, 100=normal, 999=lowest"),
    current_user: WebUser = Depends(_get_current_admin_user),
    db: _AsyncSession = Depends(_get_db_session),
):
    # 1. Get entity source_files via cascade search
    entity = await _fetch_person_data(entity_id)
    if not entity:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Entity not found: {entity_id}")

    source_files: list = entity.get("source_files") or []
    if not source_files:
        return ReparseSourcesResponse(
            entity_id=entity_id,
            total_sources=0,
            queued=0,
            skipped=0,
            failed=0,
            file_ids=[],
        )

    # Deduplicate raw_file_ids (entity may have same file listed multiple times)
    raw_file_ids = list({sf["raw_file_id"] for sf in source_files if sf.get("raw_file_id")})

    # 2. Reprocess each file
    sem = _asyncio.Semaphore(5)
    queued = skipped = failed = 0
    processed_ids = []

    task_ids: list = []

    async def _reprocess(file_id: str):
        nonlocal queued, skipped, failed
        async with sem:
            try:
                async with httpx.AsyncClient(timeout=60.0) as client:
                    resp = await client.post(f"{settings.parser_url}/files/{file_id}/reprocess")
                if resp.status_code == 200:
                    new_task_id = resp.json().get("task_id")
                    queued += 1
                    processed_ids.append(file_id)
                    task_ids.append((new_task_id, file_id))
                elif resp.status_code == 404:
                    failed += 1
                    logger.warning(f"[REPARSE_SOURCES] File {file_id} not found in parser")
                else:
                    failed += 1
                    logger.error(f"[REPARSE_SOURCES] Parser error {resp.status_code} for {file_id}")
            except Exception as e:
                failed += 1
                logger.error(f"[REPARSE_SOURCES] Error for {file_id}: {e}")

    await _asyncio.gather(*[_reprocess(fid) for fid in raw_file_ids])

    # Bulk-update priority for all queued tasks in one query
    if priority != 100 and task_ids:
        task_id_list = [t for t, _ in task_ids]
        placeholders = ", ".join(f":t{i}" for i in range(len(task_id_list)))
        params = {"p": priority}
        params.update({f"t{i}": tid for i, tid in enumerate(task_id_list)})
        await db.execute(
            _text(f"UPDATE parsing_queue SET priority = :p WHERE celery_task_id IN ({placeholders})"),
            params,
        )
        await db.commit()

    logger.info(
        f"[REPARSE_SOURCES] Admin {current_user.username} reparse for entity {entity_id}: "
        f"total={len(raw_file_ids)}, queued={queued}, skipped={skipped}, failed={failed}"
    )

    return ReparseSourcesResponse(
        entity_id=entity_id,
        total_sources=len(raw_file_ids),
        queued=queued,
        skipped=skipped,
        failed=failed,
        file_ids=processed_ids,
    )
