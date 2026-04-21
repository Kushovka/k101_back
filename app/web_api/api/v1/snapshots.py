"""
Snapshots endpoints: saved search result snapshots for a user.

URL pattern: /users/snapshots[/{snapshot_id}]

user_id is taken from the authenticated user's token — no need to pass it in the URL.
"""
import logging
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import Response
from sqlalchemy.ext.asyncio import AsyncSession

from dependencies import get_db_session, get_current_active_user
from models import WebUser, RequestType
from services import UserService, DossierService, ExportService
from services import dossier_cache
from schemas import SnapshotListItem, SnapshotsListResponse, SnapshotResponse

# Request types that are not exposed via the snapshots API.
# Dossiers have a dedicated download endpoint (/requests/{id}/dossier).
_SNAPSHOT_EXCLUDED_TYPES: frozenset[RequestType] = frozenset({RequestType.DOSSIER})

logger = logging.getLogger(__name__)

# No prefix here — registered under /api/v1/users in main.py
router = APIRouter(tags=["Snapshots"])


@router.get(
    "/snapshots",
    response_model=SnapshotsListResponse,
    summary="List user's snapshots",
    description="Paginated list of saved result snapshots for the authenticated user."
)
async def list_snapshots(
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=100),
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Returns only successful requests that have a saved snapshot.
    user_id is taken from the authentication token.
    """
    user_service = UserService(db)
    total, requests, total_pages = await user_service.get_user_snapshots(
        user_id=current_user.id,
        page=page,
        page_size=page_size,
        exclude_types=_SNAPSHOT_EXCLUDED_TYPES,
    )

    return SnapshotsListResponse(
        total=total,
        snapshots=[
            SnapshotListItem(
                id=req.id,
                request_type=req.request_type,
                search_query=req.search_query,
                results_count=req.results_count,
                request_date=req.request_date
            )
            for req in requests
        ],
        page=page,
        page_size=page_size,
        total_pages=total_pages
    )


@router.get(
    "/snapshots/{snapshot_id}",
    response_model=SnapshotResponse,
    summary="Get snapshot",
    description=(
        "Returns the saved result in the original search-response format. "
        "The `data` field is identical to what the search endpoint returned."
    )
)
async def get_snapshot(
    snapshot_id: int,
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    user_id is taken from the authentication token.
    Returns 404 if the snapshot doesn't exist or has no saved result.
    """
    user_service = UserService(db)
    req = await user_service.get_request_detail(
        user_id=current_user.id,
        request_id=snapshot_id
    )

    if not req or not req.result_snapshot:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Snapshot not found"
        )

    if req.request_type in {t.value for t in _SNAPSHOT_EXCLUDED_TYPES}:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Snapshot not found"
        )


    return SnapshotResponse(
        request_id=req.id,
        request_type=req.request_type,
        search_query=req.search_query,
        request_date=req.request_date,
        data=req.result_snapshot
    )


_MEDIA_TYPES = {
    "pdf":  "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "txt":  "text/plain; charset=utf-8",
}


def _extract_person_from_snapshot(snapshot: dict, person_id: Optional[str] = None) -> Optional[dict]:
    """
    Extract person data from a result_snapshot.

    Handles three snapshot formats:
    - Cascade search: {"entity": {...}, "total_records_found": N}
    - Regular search: {"total": N, "results": [{person}, ...]}
    - Bulk entity search: {"entities": [{person}, ...], "total_entities": N}
    """
    # Cascade search snapshot
    entity = snapshot.get("entity")
    if entity and isinstance(entity, dict):
        return entity

    # Regular search snapshot
    results = snapshot.get("results")
    if results and isinstance(results, list):
        if person_id:
            for r in results:
                if r.get("entity_id") == person_id or r.get("person_id") == person_id:
                    return r
        return results[0] if results else None

    # Bulk entity snapshot
    entities = snapshot.get("entities")
    if entities and isinstance(entities, list):
        if person_id:
            for e in entities:
                if e.get("entity_id") == person_id or e.get("person_id") == person_id:
                    return e
        return entities[0] if entities else None

    return None


@router.get(
    "/snapshots/{snapshot_id}/export",
    summary="Export AI dossier from snapshot",
    description=(
        "Generate an AI dossier from a previously saved search snapshot and return it as "
        "a downloadable **PDF**, **DOCX**, or **TXT** file. "
        "Person data is taken directly from the snapshot — no new search is performed. "
        "For snapshots with multiple results, use `person_id` to select a specific person."
    ),
)
async def export_dossier_from_snapshot(
    snapshot_id: int,
    export_format: str = Query(..., alias="format", description="Export format: 'pdf', 'docx', or 'txt'"),
    person_id: Optional[str] = Query(default=None, description="Entity ID to select from multi-result snapshots"),
    current_user: WebUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session),
):
    fmt = export_format.lower().strip()
    if fmt not in ("pdf", "txt", "docx"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid format. Supported values: 'pdf', 'txt', 'docx'.",
        )

    user_service = UserService(db)

    # ── Load snapshot ──────────────────────────────────────────────────
    req = await user_service.get_request_detail(
        user_id=current_user.id,
        request_id=snapshot_id,
    )
    if not req or not req.result_snapshot:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Snapshot not found",
        )

    # ── Extract person data from snapshot ─────────────────────────────
    person_data = _extract_person_from_snapshot(req.result_snapshot, person_id)
    if not person_data:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No person data found in this snapshot" + (f" for person_id={person_id}" if person_id else ""),
        )

    entity_id = person_data.get("entity_id") or person_data.get("person_id") or f"snapshot_{snapshot_id}"

    # ── Balance check ──────────────────────────────────────────────────
    cost = DossierService.get_dossier_cost()
    can_proceed, error, _request_id, _was_free, _free_remaining = await user_service.check_and_deduct_balance(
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

    # ── Check disk cache ───────────────────────────────────────────────
    cached_content = dossier_cache.get_cached(entity_id, fmt)
    if cached_content:
        logger.info(
            f"[SNAPSHOT EXPORT] User '{current_user.username}' served cached dossier "
            f"for snapshot #{snapshot_id} ({entity_id}) as {fmt.upper()}"
        )
        return Response(
            content=cached_content,
            media_type=_MEDIA_TYPES[fmt],
            headers={"Content-Disposition": f'attachment; filename="dossier_{entity_id}.{fmt}"'},
        )

    # ── Generate AI dossier via Ollama ─────────────────────────────────
    dossier_service = DossierService()
    try:
        dossier_text, generation_time = await dossier_service.generate_dossier(person_data)
        logger.info(
            f"[SNAPSHOT EXPORT] User '{current_user.username}' generated dossier "
            f"for snapshot #{snapshot_id} ({entity_id}) in {generation_time:.1f}s as {fmt.upper()}"
        )
    except TimeoutError:
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail="Dossier generation timed out. Please try again.",
        )
    except Exception as e:
        logger.error(f"[SNAPSHOT EXPORT] Ollama dossier generation failed: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="AI dossier generation failed. Please try again later.",
        )

    # ── Build file, save to cache, return ─────────────────────────────
    try:
        if fmt == "txt":
            content = ExportService.generate_txt(entity_id, dossier_text, person_data)
        elif fmt == "docx":
            content = ExportService.generate_docx(entity_id, dossier_text, person_data)
        else:
            content = ExportService.generate_pdf(entity_id, dossier_text, person_data)

        dossier_cache.save_to_cache(entity_id, fmt, content)
        return Response(
            content=content,
            media_type=_MEDIA_TYPES[fmt],
            headers={"Content-Disposition": f'attachment; filename="dossier_{entity_id}.{fmt}"'},
        )

    except ImportError as e:
        logger.error(f"[SNAPSHOT EXPORT] Missing library: {e}")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="PDF generation library is not available. Please contact support.",
        )
    except Exception as e:
        logger.error(f"[SNAPSHOT EXPORT] File generation failed for snapshot #{snapshot_id}: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Export file generation failed.",
        )
