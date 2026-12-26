from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.api.deps import (
    OptionalAuth,
    get_current_user,
    get_optional_auth,
    require_application_access,
)
from app.db.session import get_db, get_session_factory
from app.models.access_log import DocumentAccessLog
from app.models.application import Application, EducationRecord, EnteredMark
from app.models.enums import (
    CanonicalStatus,
    DocumentKind,
    NotificationEvent,
    Role,
    RunStatus,
)
from app.models.user import User
from app.models.validation import ValidationRun
from app.reports.pdf import build_validation_report
from app.schemas.application import (
    AdminAccessEventOut,
    AdminAccessHistory,
    AdminApplicationDetail,
    AdminDecisionOut,
    AdminDocumentOut,
    AdminExtractOut,
    AdminRunOut,
    AdminStatusHistoryOut,
    ApplicationCreate,
    ApplicationList,
    ApplicationOut,
    EducationRecordIn,
    EducationRecordOut,
    EducationSummary,
    ReviewOut,
    StatusHistoryOut,
    StudentAccessEventOut,
    StudentAccessHistory,
    StudentApplicationDetail,
    StudentDecisionOut,
    StudentDocumentOut,
    StudentExtractOut,
    StudentRunOut,
)
from app.services.access_log import AccessAction
from app.services.audit import write_audit
from app.services.notifications import notify, notify_status_change
from app.services.redaction import redact_value
from app.services.references import new_reference
from app.services.status import (
    canonical_status,
    change_status,
    public_status_reason,
    status_filter_values,
)
from app.services.validation import run_validation

router = APIRouter(prefix="/api/applications", tags=["applications"])


def _to_detail(
    application: Application, *, admin: bool
) -> StudentApplicationDetail | AdminApplicationDetail:
    common = {
        "id": application.id,
        "reference": application.reference,
        "applicant_name": application.applicant_name,
        "date_of_birth": application.date_of_birth,
        "father_name": application.father_name,
        "mother_name": application.mother_name,
        "phone": application.phone,
        "address": application.address,
        "is_orphan": application.is_orphan,
        "is_first_graduate": application.is_first_graduate,
        "status": canonical_status(application.status),
        "created_at": application.created_at,
        "submitted_at": application.submitted_at,
        "classes": [
            EducationSummary.model_validate(record) for record in application.classes
        ],
        "education": [
            EducationRecordOut.model_validate(record) for record in application.classes
        ],
    }
    decisions = sorted(
        list(getattr(application, "decisions", []) or []),
        key=lambda row: (row.id or 0),
    )
    latest_decision = decisions[-1] if decisions else None
    if admin:
        review = None
        if application.review_item is not None:
            item = application.review_item
            review = ReviewOut(
                id=item.id,
                status=item.status,
                priority=item.priority,
                reasons=item.reasons or [],
                run_id=item.run_id,
                assigned_to_email=(
                    item.assigned_user.email if item.assigned_user else None
                ),
                decision_comment=item.decision_comment,
                decided_by_email=(
                    item.decided_by_user.email if item.decided_by_user else None
                ),
                decided_at=item.decided_at,
                created_at=item.created_at,
                updated_at=item.updated_at,
            )
        history = sorted(
            application.status_history, key=lambda row: (row.created_at, row.id or 0)
        )
        summary = (
            application.latest_run.summary
            if application.latest_run
            and isinstance(application.latest_run.summary, dict)
            else {}
        )
        authenticity = summary.get("authenticity")
        authenticity = authenticity if isinstance(authenticity, dict) else {}
        duplicates_by_document: dict[int, list[dict]] = {}
        reuse_by_document: dict[int, list[dict]] = {}
        for record in authenticity.get("duplicates") or []:
            if isinstance(record, dict) and isinstance(record.get("document_id"), int):
                duplicates_by_document.setdefault(record["document_id"], []).append(
                    redact_value(record)
                )
        for record in authenticity.get("reuse") or []:
            if isinstance(record, dict) and isinstance(record.get("document_id"), int):
                reuse_by_document.setdefault(record["document_id"], []).append(
                    redact_value(record)
                )
        admin_documents = []
        for doc in application.documents:
            item = AdminDocumentOut.model_validate(doc)
            duplicates = duplicates_by_document.get(doc.id) or []
            reuse = reuse_by_document.get(doc.id) or []
            if duplicates or reuse:
                item = item.model_copy(
                    update={"duplicates": duplicates, "reuse": reuse}
                )
            admin_documents.append(item)
        return AdminApplicationDetail(
            **common,
            documents=admin_documents,
            latest_run=(
                AdminRunOut.model_validate(application.latest_run)
                if application.latest_run
                else None
            ),
            extracted_marks=[
                AdminExtractOut.model_validate(mark)
                for document in application.documents
                for mark in document.extracted_marks
            ],
            review=review,
            status_history=[
                AdminStatusHistoryOut(
                    status=row.to_status,
                    from_status=row.from_status,
                    changed_by=row.changed_by,
                    role_label=row.role_label,
                    reason=row.reason or "",
                    created_at=row.created_at,
                )
                for row in history
            ],
            decision=(
                AdminDecisionOut(
                    id=latest_decision.id,
                    outcome=latest_decision.outcome,
                    reasons_en=latest_decision.reasons_en or [],
                    reasons_ta=latest_decision.reasons_ta or [],
                    created_at=latest_decision.created_at,
                    run_id=latest_decision.run_id,
                    rule_trace=latest_decision.rule_trace or [],
                    settings_version=latest_decision.settings_version,
                    decided_by=latest_decision.decided_by,
                    comment=latest_decision.comment,
                )
                if latest_decision is not None
                else None
            ),
            decisions=[
                AdminDecisionOut(
                    id=decision.id,
                    outcome=decision.outcome,
                    reasons_en=decision.reasons_en or [],
                    reasons_ta=decision.reasons_ta or [],
                    created_at=decision.created_at,
                    run_id=decision.run_id,
                    rule_trace=decision.rule_trace or [],
                    settings_version=decision.settings_version,
                    decided_by=decision.decided_by,
                    comment=decision.comment,
                )
                for decision in decisions
            ],
        )
    history = sorted(
        application.status_history, key=lambda row: (row.created_at, row.id or 0)
    )
    return StudentApplicationDetail(
        **common,
        documents=[
            StudentDocumentOut.model_validate(doc) for doc in application.documents
        ],
        latest_run=(
            StudentRunOut.model_validate(application.latest_run)
            if application.latest_run
            else None
        ),
        extracted_marks=[
            StudentExtractOut.model_validate(mark)
            for document in application.documents
            for mark in document.extracted_marks
        ],
        status_history=[
            StatusHistoryOut(
                status=row.to_status,
                public_reason=public_status_reason(
                    row.to_status, row.public_reason
                ),
                created_at=row.created_at,
            )
            for row in history
        ],
        decision=(
            StudentDecisionOut(
                id=latest_decision.id,
                outcome=latest_decision.outcome,
                reasons_en=latest_decision.reasons_en or [],
                reasons_ta=latest_decision.reasons_ta or [],
                created_at=latest_decision.created_at,
            )
            if latest_decision is not None
            else None
        ),
        decisions=[
            StudentDecisionOut(
                id=decision.id,
                outcome=decision.outcome,
                reasons_en=decision.reasons_en or [],
                reasons_ta=decision.reasons_ta or [],
                created_at=decision.created_at,
            )
            for decision in decisions
        ],
    )


@router.get("", response_model=ApplicationList)
def list_applications(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    status_filter: str | None = Query(default=None, alias="status"),
    q: str | None = Query(default=None, max_length=120),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> ApplicationList:
    statement = select(Application).options(
        selectinload(Application.education_records),
        selectinload(Application.documents),
        selectinload(Application.runs),
    )
    if user.role != Role.admin.value:
        statement = statement.where(Application.student_id == user.id)
    if status_filter:
        statement = statement.where(
            Application.status.in_(status_filter_values(status_filter))
        )
    if q:
        like = f"%{q.strip()}%"
        statement = statement.where(
            or_(
                Application.reference.ilike(like),
                Application.applicant_name.ilike(like),
                Application.education_records.any(
                    EducationRecord.register_number.ilike(like)
                ),
            )
        )
    total = db.scalar(select(func.count()).select_from(statement.order_by(None).subquery())) or 0
    rows = db.scalars(
        statement.order_by(Application.created_at.desc()).offset((page - 1) * page_size).limit(page_size)
    ).unique().all()
    return ApplicationList(items=[ApplicationOut.model_validate(row) for row in rows], total=total)


def _record_model(payload: EducationRecordIn, class_level: int) -> EducationRecord:
    return EducationRecord(
        class_level=class_level,
        register_number=payload.register_number,
        exam_year=payload.exam_year,
        board=payload.board,
        marks=[
            EnteredMark(
                subject=mark.subject,
                marks_obtained=mark.marks_obtained,
                max_marks=mark.max_marks,
                grade=mark.grade,
            )
            for mark in payload.marks
        ],
    )


@router.post("", response_model=None, status_code=201)
def create_application(
    payload: ApplicationCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> StudentApplicationDetail | AdminApplicationDetail:
    reference = new_reference()
    for _ in range(5):
        if not db.scalar(select(Application.id).where(Application.reference == reference)):
            break
        reference = new_reference()
    else:  # pragma: no cover - astronomically unlikely
        raise HTTPException(status_code=500, detail="Could not allocate an application number.")

    application = Application(
        reference=reference,
        student_id=user.id,
        applicant_name=payload.applicant_name,
        date_of_birth=payload.date_of_birth,
        father_name=payload.father_name,
        mother_name=payload.mother_name,
        phone=payload.phone,
        address=payload.address,
        is_orphan=payload.is_orphan,
        is_first_graduate=payload.is_first_graduate,
        submitted_at=datetime.now(timezone.utc),
    )
    application.education_records = [
        _record_model(payload.class_10, 10),
        *([_record_model(payload.class_11, 11)] if payload.class_11 is not None else []),
        _record_model(payload.class_12, 12),
    ]
    status_entry = change_status(
        application,
        CanonicalStatus.submitted,
        user,
        "Application submitted.",
    )
    db.add(application)
    db.flush()
    write_audit(
        db,
        action="application.created",
        entity_type="application",
        entity_id=application.id,
        application_id=application.id,
        actor_id=user.id,
        actor_email=user.email,
        detail={
            "reference": application.reference,
            "classes": [record.class_level for record in application.classes],
            "subjects": sum(len(record.marks) for record in application.classes),
        },
        request=request,
    )
    if status_entry is not None:
        notify_status_change(db, application, history=status_entry)
    notify(NotificationEvent.new_application, application, db=db)
    db.commit()
    db.refresh(application)
    return _to_detail(application, admin=user.role == Role.admin.value)


@router.get("/{application_id}", response_model=None)
def get_application(
    application_id: int,
    request: Request,
    db: Session = Depends(get_db),
    auth: OptionalAuth = Depends(get_optional_auth),
) -> StudentApplicationDetail | AdminApplicationDetail:
    user, application = require_application_access(application_id, db, request, auth)
    return _to_detail(application, admin=user.role == Role.admin.value)


def _student_role_label(row: DocumentAccessLog) -> str:
    if row.user_role == Role.admin.value:
        return "Maatram reviewer"
    return "You"


@router.get("/{application_id}/document-access", response_model=None)
def application_document_access(
    application_id: int,
    request: Request,
    db: Session = Depends(get_db),
    auth: OptionalAuth = Depends(get_optional_auth),
) -> StudentAccessHistory | AdminAccessHistory:
    user, application = require_application_access(application_id, db, request, auth)
    statement = select(DocumentAccessLog).where(
        DocumentAccessLog.application_id == application.id
    )
    if user.role != Role.admin.value:
        # Students only see authorised activity on their own application.
        statement = statement.where(
            DocumentAccessLog.action != AccessAction.denied.value,
            or_(
                DocumentAccessLog.user_role == Role.admin.value,
                DocumentAccessLog.user_id == application.student_id,
            ),
        )
    rows = list(
        db.scalars(
            statement.order_by(
                DocumentAccessLog.created_at.desc(),
                DocumentAccessLog.id.desc(),
            )
        )
    )
    if user.role == Role.admin.value:
        return AdminAccessHistory(
            items=[AdminAccessEventOut.model_validate(row) for row in rows],
            total=len(rows),
        )
    return StudentAccessHistory(
        items=[
            StudentAccessEventOut(
                action=row.action,
                created_at=row.created_at,
                role_label=_student_role_label(row),
            )
            for row in rows
        ],
        total=len(rows),
    )


@router.get("/{application_id}/report.pdf")
def download_report(
    application_id: int,
    request: Request,
    db: Session = Depends(get_db),
    auth: OptionalAuth = Depends(get_optional_auth),
) -> Response:
    user, application = require_application_access(application_id, db, request, auth)
    run = application.latest_run
    if run is None or run.status != RunStatus.completed.value:
        raise HTTPException(
            status_code=409,
            detail="Run the checks before downloading a report.",
        )
    try:
        data = build_validation_report(
            application,
            run,
            include_admin=user.role == Role.admin.value,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    write_audit(
        db,
        action="report.downloaded",
        entity_type="application",
        entity_id=application.id,
        application_id=application.id,
        actor_id=user.id,
        actor_email=user.email,
        detail={"run_id": run.id, "overall": run.overall, "bytes": len(data)},
        request=request,
    )
    db.commit()
    filename = f"{application.reference}-validation.pdf"
    return Response(
        content=data,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "private, no-store",
        },
    )


@router.post("/{application_id}/validate", response_model=None, status_code=202)
def validate_application(
    application_id: int,
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    auth: OptionalAuth = Depends(get_optional_auth),
    session_factory=Depends(get_session_factory),
) -> StudentRunOut | AdminRunOut:
    user, application = require_application_access(application_id, db, request, auth)

    current_status = canonical_status(application.status)
    if current_status in (
        CanonicalStatus.approved.value,
        CanonicalStatus.rejected.value,
        CanonicalStatus.appeal_pending.value,
    ):
        raise HTTPException(
            status_code=409,
            detail="This application has already been decided and cannot be re-checked.",
        )

    kinds = {document.kind for document in application.documents}
    if not kinds & {DocumentKind.marksheet_12.value, DocumentKind.marksheet.value}:
        raise HTTPException(
            status_code=422,
            detail="Attach a Class 12 mark sheet before running the checks.",
        )
    if DocumentKind.photo.value not in kinds:
        raise HTTPException(
            status_code=422,
            detail="Attach a profile photograph before running the checks.",
        )

    active = db.scalar(
        select(ValidationRun.id).where(
            ValidationRun.application_id == application.id,
            ValidationRun.status.in_([RunStatus.pending.value, RunStatus.running.value]),
        )
    )
    if active:
        raise HTTPException(status_code=409, detail="Checks are already running on this application.")

    run = ValidationRun(application_id=application.id, status=RunStatus.pending.value)
    if current_status == CanonicalStatus.correction_required.value:
        change_status(
            application,
            CanonicalStatus.reverification_pending,
            user,
            "Corrections submitted for re-verification.",
        )
    status_entry = change_status(
        application,
        CanonicalStatus.processing,
        user,
        "Verification checks started.",
    )
    db.add(run)
    db.flush()
    write_audit(
        db,
        action="validation.started",
        entity_type="validation_run",
        entity_id=run.id,
        application_id=application.id,
        actor_id=user.id,
        actor_email=user.email,
        detail={"documents": len(application.documents)},
        request=request,
    )
    if status_entry is not None:
        notify_status_change(db, application, history=status_entry)
    db.commit()
    db.refresh(run)

    background_tasks.add_task(run_validation, run.id, session_factory)
    if user.role == Role.admin.value:
        return AdminRunOut.model_validate(run)
    return StudentRunOut.model_validate(run)


@router.delete("/{application_id}", status_code=204)
def delete_application(
    application_id: int,
    request: Request,
    db: Session = Depends(get_db),
    auth: OptionalAuth = Depends(get_optional_auth),
):
    user, application = require_application_access(application_id, db, request, auth)
    if canonical_status(application.status) != CanonicalStatus.submitted.value:
        raise HTTPException(status_code=409, detail="A reviewed application cannot be deleted.")
    reference = application.reference
    db.delete(application)
    write_audit(
        db,
        action="application.deleted",
        entity_type="application",
        entity_id=application_id,
        application_id=application_id,
        actor_id=user.id,
        actor_email=user.email,
        detail={"reference": reference},
        request=request,
    )
    db.commit()
    return None
