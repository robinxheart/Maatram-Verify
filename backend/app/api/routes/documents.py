from __future__ import annotations

from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import (
    OptionalAuth,
    get_optional_auth,
    require_application_access,
)
from app.core.config import get_settings, rules
from app.db.session import get_db
from app.models.application import Application
from app.models.document import Document
from app.models.enums import DocumentKind, Role
from app.models.user import User
from app.ocr.classify import classify_document
from app.ocr.types import OcrUnavailable
from app.schemas.application import (
    AdminDocumentOut,
    AdminUploadResult,
    StudentDocumentOut,
    StudentUploadResult,
)
from app.services import appeals as appeal_service
from app.services import preview as preview_service
from app.services import storage
from app.services.access_log import log_denied_access, log_document_access
from app.services.audit import write_audit
from app.services.document_extract import (
    authenticity_payload,
    build_extracted_payload,
    qr_result_payload,
)
from app.services.redaction import redact_value
from app.services.settings import effective_settings

router = APIRouter(prefix="/api", tags=["documents"])

SUPPORTED_KINDS_TEXT = ", ".join(sorted(DocumentKind.supported()))


def _require_user(
    db: Session,
    request: Request,
    auth: OptionalAuth,
    document_id: int,
) -> User:
    """Require a valid session, committing a denied row before raising 401."""

    if auth.user is not None:
        return auth.user
    document = db.get(Document, document_id)
    log_denied_access(
        db,
        request=request,
        document=document,
        document_id=document_id,
    )
    if auth.error is not None:
        raise auth.error
    raise HTTPException(
        status_code=401,
        detail="Sign in to continue.",
        headers={"WWW-Authenticate": "Bearer"},
    )


def _document_or_404(
    db: Session,
    document_id: int,
    user: User,
    request: Request | None = None,
) -> tuple[Document, Application]:
    document = db.get(Document, document_id)
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    application = db.get(Application, document.application_id)
    if application is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    if user.role != Role.admin.value and application.student_id != user.id:
        if request is not None:
            log_denied_access(db, request=request, user=user, document=document)
        raise HTTPException(status_code=403, detail="This document belongs to another applicant.")
    return document, application


@router.post(
    "/applications/{application_id}/documents",
    response_model=None,
    status_code=201,
)
async def upload_document(
    application_id: int,
    request: Request,
    kind: str = Form("auto"),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    auth: OptionalAuth = Depends(get_optional_auth),
) -> StudentUploadResult | AdminUploadResult:
    user, application = require_application_access(application_id, db, request, auth)
    if user.role != Role.admin.value:
        _, settings_values = effective_settings(db)
        block = appeal_service.edit_block_reason(db, application, settings_values)
        if block:
            raise HTTPException(status_code=409, detail=block)
    config = rules()
    requested = (kind or "auto").strip().lower()
    cap = min(get_settings().max_upload_mb, config["uploads"]["max_mb"]) * 1024 * 1024
    data = await file.read(cap + 1)
    if len(data) > cap:
        raise HTTPException(status_code=413, detail=f"File is larger than {cap // (1024 * 1024)} MB.")
    try:
        fmt, pages, size = storage.validate_upload(data, "document")
    except storage.UploadError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    warnings: list[str] = []
    if requested == "auto":
        try:
            classification = classify_document(data, storage.MIME[fmt])
        except OcrUnavailable as exc:
            raise HTTPException(
                status_code=422,
                detail="The document could not be read automatically. Choose its type explicitly.",
            ) from exc
        except Exception as exc:  # noqa: BLE001 - upload must not fail with a stack trace
            raise HTTPException(
                status_code=422,
                detail="The document could not be classified. Choose its type explicitly.",
            ) from exc
        if classification is None:
            raise HTTPException(
                status_code=422,
                detail=(
                    "The document type could not be identified from its content. "
                    f"Choose one of: {SUPPORTED_KINDS_TEXT}."
                ),
            )
        resolved = str(classification.get("kind") or "")
        if resolved not in DocumentKind.supported():
            raise HTTPException(
                status_code=422,
                detail="The detected document type is not supported. Choose the type explicitly.",
            )
        classification = {
            **classification,
            "kind": resolved,
            "requested": "auto",
        }
        if resolved == "photo" and fmt == "pdf":
            raise HTTPException(
                status_code=422,
                detail="A profile photo must be a JPEG or PNG, not a PDF.",
            )
        note = classification.get("note")
        if note:
            warnings.append(str(note))
        elif classification.get("ambiguous"):
            warnings.append(
                "The content matched more than one document type. Confirm the type "
                "before running the checks."
            )
    else:
        resolved = DocumentKind.normalise(requested)
        if resolved is None:
            raise HTTPException(
                status_code=422,
                detail=f"kind must be auto or one of: {SUPPORTED_KINDS_TEXT}.",
            )
        try:
            storage.validate_upload(data, resolved)
        except storage.UploadError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        classification = {
            "method": "override",
            "kind": resolved,
            "requested": requested,
            "confidence": 100.0,
        }
        if requested != resolved:
            classification["legacy_alias"] = True

    slot = str(
        config.get("documents", {})
        .get("kinds", {})
        .get(resolved, {})
        .get("slot", "single")
    )
    digest = storage.checksum(data)
    phash, width, height = storage.phash_bytes(data, fmt)

    replaced: list[Document] = []
    if slot == "single":
        replaced = list(
            db.scalars(
                select(Document).where(
                    Document.application_id == application.id,
                    Document.kind == resolved,
                )
            )
        )

    excluded_ids = {document.id for document in replaced}
    student_documents = list(
        db.scalars(
            select(Document)
            .join(Application, Application.id == Document.application_id)
            .where(Application.student_id == application.student_id)
        )
    )

    exact = next(
        (
            item
            for item in student_documents
            if item.sha256 == digest and item.id not in excluded_ids
        ),
        None,
    )
    near = None
    if exact is None and phash:
        limit = config["validation"]["duplicate_phash_distance"]
        near = next(
            (
                item
                for item in student_documents
                if item.phash
                and item.id not in excluded_ids
                and storage.hamming_hex(item.phash, phash) <= limit
            ),
            None,
        )

    safe_name = storage.safe_filename(file.filename or f"{resolved}.{fmt}")
    stored_name, _path = storage.store_bytes(application.id, data)
    document = Document(
        application_id=application.id,
        kind=resolved,
        classification=classification,
        original_filename=safe_name,
        stored_name=stored_name,
        mime_type=storage.MIME[fmt],
        size_bytes=size,
        sha256=digest,
        phash=phash,
        page_count=pages,
        width=width,
        height=height,
        encrypted=True,
        duplicate_of_id=(exact or near).id if (exact or near) else None,
        uploaded_by_id=user.id,
    )
    db.add(document)
    db.flush()

    if exact is not None:
        warnings.append(
            f"This is byte-for-byte the same file as {exact.original_filename}. "
            "The duplicate is recorded and will be flagged."
        )
    elif near is not None:
        warnings.append(
            f"This looks nearly identical to {near.original_filename}. "
            "The near duplicate is recorded and will be flagged."
        )

    for old in replaced:
        storage.delete_document_file(old)
        db.delete(old)
        write_audit(
            db,
            action="document.replaced",
            entity_type="document",
            entity_id=old.id,
            application_id=application.id,
            actor_id=user.id,
            actor_email=user.email,
            detail={"filename": old.original_filename, "kind": resolved},
            request=request,
        )

    write_audit(
        db,
        action="document.uploaded",
        entity_type="document",
        entity_id=document.id,
        application_id=application.id,
        actor_id=user.id,
        actor_email=user.email,
        detail={
            "filename": document.original_filename,
            "kind": resolved,
            "requested_kind": requested,
            "classification": {
                "method": classification.get("method"),
                "score": classification.get("score"),
                "confidence": classification.get("confidence"),
                "ambiguous": classification.get("ambiguous", False),
            },
            "bytes": size,
            "sha256": digest[:12],
            "duplicate_of": document.duplicate_of_id,
        },
        request=request,
    )
    db.commit()
    db.refresh(document)
    if user.role == Role.admin.value:
        return AdminUploadResult(
            document=AdminDocumentOut.model_validate(document),
            warnings=warnings,
        )
    return StudentUploadResult(
        document=StudentDocumentOut.model_validate(document),
        warnings=warnings,
    )


@router.get("/documents/{document_id}/file")
def download_document(
    document_id: int,
    request: Request,
    download: bool = False,
    db: Session = Depends(get_db),
    auth: OptionalAuth = Depends(get_optional_auth),
) -> Response:
    user = _require_user(db, request, auth, document_id)
    document, _application = _document_or_404(db, document_id, user, request)
    if user.role != Role.admin.value:
        log_denied_access(db, request=request, user=user, document=document)
        raise HTTPException(status_code=403, detail="Admin access required.")
    try:
        data = storage.read_document_bytes(document)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=410, detail="The stored file is missing.") from exc
    log_document_access(
        db,
        action="download" if download else "view",
        user=user,
        document=document,
        request=request,
    )
    filename = quote(document.original_filename)
    disposition = "attachment" if download else "inline"
    return Response(
        content=data,
        media_type=document.mime_type,
        headers={
            "Content-Disposition": f"{disposition}; filename*=UTF-8''{filename}",
            "Cache-Control": "private, no-store",
        },
    )


@router.get("/documents/{document_id}/preview")
def preview_document(
    document_id: int,
    request: Request,
    db: Session = Depends(get_db),
    auth: OptionalAuth = Depends(get_optional_auth),
) -> Response:
    user = _require_user(db, request, auth, document_id)
    document, _application = _document_or_404(db, document_id, user, request)
    try:
        data = storage.read_document_bytes(document)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=410, detail="The stored file is missing.") from exc
    expected_last4 = None
    if (
        document.kind == DocumentKind.aadhaar.value
        and document.aadhaar_record is not None
    ):
        expected_last4 = document.aadhaar_record.last4
    try:
        result = preview_service.render_preview(
            data,
            document.mime_type,
            kind=document.kind,
            expected_aadhaar_last4=expected_last4,
        )
    except preview_service.PreviewUnavailable as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    log_document_access(
        db,
        action="preview",
        user=user,
        document=document,
        request=request,
    )
    headers = {
        "Cache-Control": "no-store",
        "Content-Disposition": "inline",
    }
    if result.hidden:
        headers["X-Preview-Hidden"] = "true"
    return Response(
        content=result.content,
        media_type=result.media_type,
        headers=headers,
    )


@router.get("/documents/{document_id}/extracted")
def document_extracted(
    document_id: int,
    request: Request,
    db: Session = Depends(get_db),
    auth: OptionalAuth = Depends(get_optional_auth),
) -> dict:
    user = _require_user(db, request, auth, document_id)
    document, _application = _document_or_404(db, document_id, user, request)
    payload = build_extracted_payload(
        document,
        include_internal=user.role == Role.admin.value,
    )
    log_document_access(
        db,
        action="view",
        user=user,
        document=document,
        request=request,
    )
    return payload


@router.delete("/documents/{document_id}", status_code=204)
def delete_document(
    document_id: int,
    request: Request,
    db: Session = Depends(get_db),
    auth: OptionalAuth = Depends(get_optional_auth),
):
    user = _require_user(db, request, auth, document_id)
    document, application = _document_or_404(db, document_id, user, request)
    if user.role != Role.admin.value:
        _, settings_values = effective_settings(db)
        block = appeal_service.edit_block_reason(db, application, settings_values)
        if block:
            raise HTTPException(status_code=409, detail=block)
    filename = document.original_filename
    kind = document.kind
    try:
        storage.delete_document_file(document)
    except OSError:
        pass
    db.delete(document)
    write_audit(
        db,
        action="document.deleted",
        entity_type="document",
        entity_id=document_id,
        application_id=application.id,
        actor_id=user.id,
        actor_email=user.email,
        detail={"filename": filename, "kind": kind},
        request=request,
    )
    db.commit()
    return None


@router.get("/documents/{document_id}/meta")
def document_meta(
    document_id: int,
    request: Request,
    db: Session = Depends(get_db),
    auth: OptionalAuth = Depends(get_optional_auth),
) -> dict:
    user = _require_user(db, request, auth, document_id)
    document, _application = _document_or_404(db, document_id, user, request)
    path: Path = storage.document_path(document)
    payload = {
        "id": document.id,
        "filename": document.original_filename,
        "kind": document.kind,
        "kind_label": document.kind_label,
        "classification": document.classification,
        "masked_aadhaar": document.masked_aadhaar,
        "mime_type": document.mime_type,
        "size_bytes": document.size_bytes,
        "page_count": document.page_count,
        "width": document.width,
        "height": document.height,
        "encrypted": document.encrypted,
        "stored": path.exists(),
        "duplicate_of_id": document.duplicate_of_id,
    }
    if user.role == Role.admin.value:
        payload["authenticity"] = (
            authenticity_payload(document.authenticity)
            if document.authenticity is not None
            else None
        )
        payload["qr_result"] = (
            qr_result_payload(document.qr_result)
            if document.qr_result is not None
            else None
        )
    payload = redact_value(payload)
    if user.role != Role.admin.value:
        payload.pop("classification", None)
        payload.pop("duplicate_of_id", None)
    return payload
