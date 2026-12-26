from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.api.deps import require_admin
from app.core.config import rules
from app.db.session import get_db, get_session_factory
from app.models.access_log import DocumentAccessLog
from app.models.accuracy import AccuracyRun
from app.models.appeal import Appeal
from app.models.application import Application
from app.models.document import (
    Document,
    DocumentAuthenticity,
    DocumentQrResult,
    ExtractedMark,
)
from app.models.enums import (
    AppealStatus,
    CanonicalStatus,
    NotificationEvent,
    ReviewStatus,
    Role,
    RunStatus,
)
from app.models.review import AuditLog, ReviewItem
from app.models.user import User
from app.models.validation import Finding, ValidationRun
from app.schemas.application import (
    AdminAccessEventOut,
    AdminAccessPage,
    AdminAppealOut,
    AdminDecisionOut,
    AppealDecideRequest,
    AppealReasonRequest,
    ApplicationList,
    ApplicationOut,
    DecisionOverrideRequest,
    MarkCorrection,
    ReopenRequest,
    ReviewDecision,
)
from app.services.access_log import (
    ACCESS_ACTION_SET,
    AccessAction,
    log_document_access,
)
from app.services import appeals as appeal_service
from app.services.audit import write_audit
from app.services.decisions import (
    appeal_deadline_for,
    manual_trace_entry,
    outcome_reasons,
    override_decision,
    store_decision,
)
from app.services.evaluation import latest_run_summary, run_evaluation
from app.services.notifications import notify, notify_status_change
from app.services.redaction import redact_value
from app.services.settings import effective_settings
from app.services.status import (
    IllegalStatusTransition,
    canonical_status,
    change_status,
)
from app.services.validation import run_validation

router = APIRouter(prefix="/api/admin", tags=["admin"])


@router.get("/overview")
def overview(db: Session = Depends(get_db), _: User = Depends(require_admin)) -> dict:
    status_rows = db.execute(
        select(Application.status, func.count()).group_by(Application.status)
    ).all()
    by_status: dict[str, int] = {}
    for stored_status, count in status_rows:
        key = canonical_status(stored_status)
        by_status[key] = by_status.get(key, 0) + count
    total = sum(by_status.values())
    students = db.scalar(select(func.count()).select_from(User).where(User.role == Role.student.value)) or 0
    open_reviews = (
        db.scalar(
            select(func.count()).select_from(ReviewItem).where(ReviewItem.status == "open")
        )
        or 0
    )
    mismatches = (
        db.scalar(select(func.count()).select_from(Finding).where(Finding.result == "mismatch")) or 0
    )
    photo_fails = (
        db.scalar(
            select(func.count())
            .select_from(Finding)
            .where(Finding.category == "photo", Finding.result == "fail")
        )
        or 0
    )
    recent = db.scalars(
        select(Application).order_by(Application.created_at.desc()).limit(6)
    ).all()
    processing = (
        db.scalar(
            select(func.count())
            .select_from(ValidationRun)
            .where(
                ValidationRun.status.in_(
                    [RunStatus.pending.value, RunStatus.running.value]
                )
            )
        )
        or 0
    )
    run_rows = db.execute(
        select(ValidationRun, Application)
        .join(Application, Application.id == ValidationRun.application_id)
        .where(
            ValidationRun.status.in_(
                [RunStatus.completed.value, RunStatus.failed.value]
            )
        )
        .order_by(ValidationRun.created_at.desc(), ValidationRun.id.desc())
        .limit(8)
    ).all()
    activity = []
    for run, application in run_rows:
        summary = run.summary or {}
        activity.append(
            {
                "id": run.id,
                "application_id": application.id,
                "reference": application.reference,
                "applicant_name": application.applicant_name,
                "class_12_year": application.class_12.exam_year if application.class_12 else None,
                "status": run.status,
                "overall": run.overall,
                "verdict": summary.get("verdict"),
                "matched": summary.get("matched", 0),
                "mismatched": summary.get("mismatched", 0),
                "critical": summary.get("critical", 0),
                "warnings": summary.get("warnings", 0),
                "engine": summary.get("engine"),
                "ocr_confidence": summary.get("ocr_confidence"),
                "finished_at": run.finished_at.isoformat() if run.finished_at else None,
                "error": run.error,
            }
        )
    return {
        "total_applications": total,
        "students": students,
        "by_status": by_status,
        "open_reviews": open_reviews,
        "mismatch_findings": mismatches,
        "photo_failures": photo_fails,
        "recent": [ApplicationOut.model_validate(row).model_dump(mode="json") for row in recent],
        "verified": by_status.get(CanonicalStatus.verified.value, 0)
        + by_status.get(CanonicalStatus.approved.value, 0),
        "processing": processing,
        "activity": activity,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


@router.get("/reviews")
def review_queue(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
    status_filter: str = Query(default="active", alias="status"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> dict:
    allowed = {status.value for status in ReviewStatus} | {"active", "all"}
    if status_filter not in allowed:
        raise HTTPException(status_code=422, detail="Unknown review status.")

    counts = {status.value: 0 for status in ReviewStatus}
    for status, count in db.execute(
        select(ReviewItem.status, func.count()).group_by(ReviewItem.status)
    ).all():
        if status in counts:
            counts[status] = count
    counts["active"] = counts[ReviewStatus.open.value] + counts[ReviewStatus.in_review.value]
    counts["all"] = sum(counts[status.value] for status in ReviewStatus)

    conditions = []
    if status_filter == "active":
        conditions.append(
            ReviewItem.status.in_(
                [ReviewStatus.open.value, ReviewStatus.in_review.value]
            )
        )
    elif status_filter != "all":
        conditions.append(ReviewItem.status == status_filter)

    total = (
        db.scalar(
            select(func.count()).select_from(ReviewItem).where(*conditions)
        )
        or 0
    )
    rows = db.execute(
        select(ReviewItem, Application, ValidationRun)
        .join(Application, Application.id == ReviewItem.application_id)
        .outerjoin(ValidationRun, ValidationRun.id == ReviewItem.run_id)
        .where(*conditions)
        .order_by(ReviewItem.priority.asc(), ReviewItem.created_at.asc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    application_ids = {application.id for _, application, _ in rows}
    qr_mismatch_applications: set[int] = set()
    persisted_high_applications: set[int] = set()
    if application_ids:
        qr_mismatch_applications = set(
            db.scalars(
                select(DocumentQrResult.application_id).where(
                    DocumentQrResult.application_id.in_(application_ids),
                    DocumentQrResult.status == "mismatch",
                )
            ).all()
        )
        persisted_high_applications = set(
            db.scalars(
                select(Document.application_id)
                .join(
                    DocumentAuthenticity,
                    DocumentAuthenticity.document_id == Document.id,
                )
                .where(
                    Document.application_id.in_(application_ids),
                    DocumentAuthenticity.band == "high",
                )
            ).all()
        )

    actor_ids = {
        actor_id
        for item, _, _ in rows
        for actor_id in (item.assigned_to, item.decided_by)
        if actor_id is not None
    }
    emails = (
        dict(
            db.execute(
                select(User.id, User.email).where(User.id.in_(actor_ids))
            ).all()
        )
        if actor_ids
        else {}
    )

    items = []
    for item, application, run in rows:
        summary = (run.summary or {}) if run is not None else {}
        authenticity = summary.get("authenticity")
        high_risk = application.id in qr_mismatch_applications or (
            application.id in persisted_high_applications
        )
        if isinstance(authenticity, dict):
            high_risk = (
                high_risk
                or any(
                    isinstance(document, dict)
                    and str(document.get("band") or "").lower() == "high"
                    for document in authenticity.get("documents") or []
                )
                or bool(authenticity.get("duplicates"))
                or bool(authenticity.get("reuse"))
            )
        items.append(
            {
                "id": item.id,
                "application_id": application.id,
                "reference": application.reference,
                "applicant_name": application.applicant_name,
                "class_12_year": application.class_12.exam_year if application.class_12 else None,
                "application_status": canonical_status(application.status),
                "status": item.status,
                "priority": item.priority,
                "reasons": item.reasons or [],
                "high_risk": high_risk,
                "run_id": item.run_id,
                "overall": run.overall if run is not None else None,
                "matched": summary.get("matched", 0),
                "mismatched": summary.get("mismatched", 0),
                "critical": summary.get("critical", 0),
                "warnings": summary.get("warnings", 0),
                "ocr_confidence": summary.get("ocr_confidence"),
                "assigned_to_email": emails.get(item.assigned_to),
                "decided_by_email": emails.get(item.decided_by),
                "decision_comment": item.decision_comment,
                "decided_at": item.decided_at.isoformat() if item.decided_at else None,
                "created_at": item.created_at.isoformat(),
                "updated_at": item.updated_at.isoformat(),
                "run_finished_at": run.finished_at.isoformat() if run and run.finished_at else None,
            }
        )
    return {
        "items": items,
        "counts": counts,
        "total": total,
        "page": page,
        "page_size": page_size,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


def _review_for_decision(db: Session, review_id: int) -> tuple[ReviewItem, Application]:
    item = db.get(ReviewItem, review_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Review item not found.")
    if item.status not in (ReviewStatus.open.value, ReviewStatus.in_review.value):
        raise HTTPException(status_code=409, detail="This review item was already decided.")
    application = db.get(Application, item.application_id)
    if application is None:
        raise HTTPException(status_code=404, detail="Application not found.")
    return item, application


def _decide_review(
    review_id: int,
    decision: str,
    payload: ReviewDecision,
    request: Request,
    db: Session,
    admin: User,
) -> dict:
    item, application = _review_for_decision(db, review_id)
    settings_version, settings_values = effective_settings(db)
    safe_comment = str(redact_value(" ".join(payload.comment.split())))
    now = datetime.now(timezone.utc)
    item.status = decision
    item.decision_comment = safe_comment
    item.decided_by = admin.id
    item.decided_at = now
    if item.assigned_to is None:
        item.assigned_to = admin.id
    if decision == ReviewStatus.approved.value:
        status_entry = change_status(
            application,
            CanonicalStatus.approved,
            admin,
            "Application approved after review.",
        )
    else:
        status_entry = change_status(
            application,
            CanonicalStatus.rejected,
            admin,
            "Application rejected after review.",
        )
    outcome = (
        CanonicalStatus.approved.value
        if decision == ReviewStatus.approved.value
        else CanonicalStatus.rejected.value
    )
    reasons_en, reasons_ta, _ = outcome_reasons(outcome)
    store_decision(
        db,
        application,
        outcome=outcome,
        rule_trace=[manual_trace_entry(outcome, rule_id="admin_review")],
        reasons_en=reasons_en,
        reasons_ta=reasons_ta,
        settings_version=settings_version,
        run_id=item.run_id,
        decided_by=admin.email,
        comment=safe_comment,
    )
    write_audit(
        db,
        action=f"review.{decision}",
        entity_type="review_item",
        entity_id=item.id,
        application_id=application.id,
        actor_id=admin.id,
        actor_email=admin.email,
        detail={
            "reference": application.reference,
            "run_id": item.run_id,
            "comment": safe_comment,
        },
        request=request,
    )
    if status_entry is not None:
        deadline = (
            appeal_deadline_for(settings_values)
            if decision == ReviewStatus.rejected.value
            else None
        )
        notify_status_change(
            db,
            application,
            history=status_entry,
            appeal_deadline=deadline,
        )
    db.commit()
    return {
        "id": item.id,
        "status": item.status,
        "application_id": application.id,
        "application_status": canonical_status(application.status),
        "decided_at": now.isoformat(),
        "decided_by_email": admin.email,
    }


@router.post("/reviews/{review_id}/approve")
def approve_review(
    review_id: int,
    payload: ReviewDecision,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
) -> dict:
    return _decide_review(
        review_id, ReviewStatus.approved.value, payload, request, db, admin
    )


@router.post("/reviews/{review_id}/reject")
def reject_review(
    review_id: int,
    payload: ReviewDecision,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
) -> dict:
    return _decide_review(
        review_id, ReviewStatus.rejected.value, payload, request, db, admin
    )


@router.post("/applications/{application_id}/override")
def override_application_decision(
    application_id: int,
    payload: DecisionOverrideRequest,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
) -> dict:
    application = db.get(Application, application_id)
    if application is None:
        raise HTTPException(status_code=404, detail="Application not found.")
    settings_version, settings_values = effective_settings(db)
    try:
        decision, info = override_decision(
            db,
            application,
            outcome=payload.outcome,
            comment=payload.comment,
            admin=admin,
            settings_version=settings_version,
            settings=settings_values,
            request=request,
        )
    except IllegalStatusTransition as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    db.commit()
    decision_payload = AdminDecisionOut(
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
    ).model_dump(mode="json")
    return {
        "application_id": application.id,
        "outcome": decision.outcome,
        "status": canonical_status(application.status),
        "previous_status": info["previous_status"],
        "decision": decision_payload,
    }


@router.patch("/documents/{document_id}/marks/{mark_id}")
def correct_extracted_mark(
    document_id: int,
    mark_id: int,
    payload: MarkCorrection,
    request: Request,
    background: BackgroundTasks,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
    session_factory=Depends(get_session_factory),
) -> dict:
    """Store an admin correction and re-check the application.

    The corrected value is kept separately from the OCR read so the original
    evidence stays visible. The next run applies it when comparing marks and
    when showing the extracted rows, so a corrected subject can clear exactly
    the finding it was meant to fix.
    """

    document = db.get(Document, document_id)
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    mark = db.get(ExtractedMark, mark_id)
    if mark is None or mark.document_id != document.id:
        raise HTTPException(
            status_code=404, detail="Extracted mark not found on this document."
        )
    application = db.get(Application, document.application_id)
    if application is None:
        raise HTTPException(status_code=404, detail="Application not found.")
    current_status = canonical_status(application.status)
    if current_status in (
        CanonicalStatus.approved.value,
        CanonicalStatus.rejected.value,
        CanonicalStatus.appeal_pending.value,
    ):
        raise HTTPException(
            status_code=409,
            detail="This application has already been decided and cannot be corrected.",
        )
    active = db.scalar(
        select(ValidationRun.id).where(
            ValidationRun.application_id == application.id,
            ValidationRun.status.in_(
                [RunStatus.pending.value, RunStatus.running.value]
            ),
        )
    )
    if active:
        raise HTTPException(
            status_code=409, detail="Checks are already running on this application."
        )

    subject = " ".join(payload.subject.split()) if payload.subject else None
    before = {
        "subject": mark.corrected_subject or mark.subject_raw,
        "marks_obtained": (
            mark.corrected_marks
            if mark.corrected_marks is not None
            else mark.marks_obtained
        ),
    }
    if subject:
        mark.corrected_subject = subject
    mark.corrected_marks = payload.marks_obtained
    mark.corrected_by = admin.id
    mark.corrected_at = datetime.now(timezone.utc)
    after = {
        "subject": mark.corrected_subject or mark.subject_raw,
        "marks_obtained": mark.corrected_marks,
    }

    run = ValidationRun(application_id=application.id, status=RunStatus.pending.value)
    if current_status == CanonicalStatus.correction_required.value:
        change_status(
            application,
            CanonicalStatus.reverification_pending,
            admin,
            "Re-verification started after a reviewer correction.",
        )
    status_entry = change_status(
        application,
        CanonicalStatus.processing,
        admin,
        "A reviewer corrected a mark; checks are running again.",
    )
    db.add(run)
    db.flush()
    log_document_access(
        db,
        action=AccessAction.correct_value,
        user=admin,
        document=document,
        request=request,
        commit=False,
    )
    write_audit(
        db,
        action="mark.corrected",
        entity_type="extracted_mark",
        entity_id=mark.id,
        application_id=application.id,
        actor_id=admin.id,
        actor_email=admin.email,
        detail={
            "reference": application.reference,
            "document_id": document.id,
            "document_label": document.kind_label,
            "filename": document.original_filename,
            "run_id": run.id,
            "before": before,
            "after": after,
        },
        request=request,
    )
    if status_entry is not None:
        notify_status_change(db, application, history=status_entry)
    db.commit()
    db.refresh(run)
    db.refresh(mark)

    background.add_task(run_validation, run.id, session_factory)
    return {
        "mark": {
            "id": mark.id,
            "document_id": mark.document_id,
            "subject_raw": mark.subject_raw,
            "subject_norm": mark.subject_norm,
            "marks_obtained": mark.marks_obtained,
            "max_marks": mark.max_marks,
            "grade": mark.grade,
            "confidence": mark.confidence,
            "page": mark.page,
            "corrected_subject": mark.corrected_subject,
            "corrected_marks": mark.corrected_marks,
        },
        "run": {"id": run.id, "status": run.status},
    }


APPEAL_STATUSES = {item.value for item in AppealStatus}


def _appeal_or_404(db: Session, appeal_id: int) -> tuple[Appeal, Application]:
    appeal = db.get(Appeal, appeal_id)
    if appeal is None:
        raise HTTPException(status_code=404, detail="Appeal not found.")
    application = db.get(Application, appeal.application_id)
    if application is None:
        raise HTTPException(status_code=404, detail="Application not found.")
    return appeal, application


def _admin_appeal_payload(appeal: Appeal, application: Application) -> dict:
    return AdminAppealOut(
        id=appeal.id,
        application_id=appeal.application_id,
        status=appeal.status,
        reason=appeal.reason,
        deadline=appeal.deadline,
        document_ids=list(appeal.document_ids or []),
        decision_reason=appeal.decision_reason,
        decided_at=appeal.decided_at,
        created_at=appeal.created_at,
        student_id=appeal.student_id,
        rejection_decision_id=appeal.rejection_decision_id,
        decided_by_id=appeal.decided_by_id,
        decided_by_email=appeal.decided_by_email,
        updated_at=appeal.updated_at,
        application_reference=application.reference,
        applicant_name=application.applicant_name,
        application_status=canonical_status(application.status),
    ).model_dump(mode="json")


def _decide_appeal(
    appeal_id: int,
    outcome: str,
    payload: AppealReasonRequest,
    request: Request,
    db: Session,
    admin: User,
) -> dict:
    appeal, application = _appeal_or_404(db, appeal_id)
    if appeal.status != AppealStatus.pending.value:
        raise HTTPException(status_code=409, detail="This appeal was already decided.")
    current_status = canonical_status(application.status)
    if current_status != CanonicalStatus.appeal_pending.value:
        raise HTTPException(
            status_code=409,
            detail="Only an application with a pending appeal can be decided here.",
        )
    if outcome not in (AppealStatus.approved.value, AppealStatus.rejected.value):
        raise HTTPException(status_code=422, detail="outcome must be approved or rejected.")

    safe_reason = str(redact_value(" ".join(payload.reason.split())))
    settings_version, _ = effective_settings(db)
    now = datetime.now(timezone.utc)
    new_status = (
        CanonicalStatus.approved.value
        if outcome == AppealStatus.approved.value
        else CanonicalStatus.rejected.value
    )
    appeal.status = outcome
    appeal.decision_reason = safe_reason
    appeal.decided_by_id = admin.id
    appeal.decided_by_email = admin.email
    appeal.decided_at = now
    status_entry = change_status(
        application,
        CanonicalStatus(new_status),
        admin,
        f"Appeal {outcome}: {safe_reason}",
    )

    reasons_en, reasons_ta, _ = outcome_reasons(new_status)
    latest_run = getattr(application, "latest_run", None)
    decision = store_decision(
        db,
        application,
        outcome=new_status,
        rule_trace=[
            manual_trace_entry(
                new_status, rule_id="appeal_decision", comment=safe_reason
            )
        ],
        reasons_en=reasons_en,
        reasons_ta=reasons_ta,
        settings_version=settings_version,
        run_id=getattr(latest_run, "id", None),
        decided_by=admin.email,
        comment=safe_reason,
    )
    item = application.review_item
    if item is not None and item.status in (
        ReviewStatus.open.value,
        ReviewStatus.in_review.value,
    ):
        item.status = outcome
        item.decision_comment = safe_reason
        item.decided_by = admin.id
        item.decided_at = now
        if item.assigned_to is None:
            item.assigned_to = admin.id
    write_audit(
        db,
        action=f"appeal.{outcome}",
        entity_type="appeal",
        entity_id=appeal.id,
        application_id=application.id,
        actor_id=admin.id,
        actor_email=admin.email,
        detail={
            "reference": application.reference,
            "appeal_id": appeal.id,
            "outcome": outcome,
            "reason": safe_reason,
            "decision_id": decision.id,
        },
        request=request,
    )
    notify(NotificationEvent.appeal_decision, application, db=db)
    db.commit()
    db.refresh(appeal)
    db.refresh(application)
    appeal_payload = _admin_appeal_payload(appeal, application)
    decision_payload = AdminDecisionOut(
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
    ).model_dump(mode="json")
    return {
        "id": appeal.id,
        "status": appeal.status,
        "outcome": new_status,
        "application_id": application.id,
        "application_status": canonical_status(application.status),
        "previous_status": current_status,
        "decided_at": now.isoformat(),
        "decided_by_email": admin.email,
        "appeal": appeal_payload,
        "decision": decision_payload,
    }


@router.get("/appeals")
def list_appeals(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
    status: str | None = None,
    application_id: int | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> dict:
    status_filter = None
    if status is not None:
        status_filter = status.strip().lower()
        if status_filter not in APPEAL_STATUSES:
            raise HTTPException(
                status_code=422,
                detail=(
                    "status must be one of: "
                    + ", ".join(sorted(APPEAL_STATUSES))
                    + "."
                ),
            )
    conditions = []
    if status_filter is not None:
        conditions.append(Appeal.status == status_filter)
    if application_id is not None:
        conditions.append(Appeal.application_id == application_id)
    total = (
        db.scalar(
            select(func.count()).select_from(Appeal).where(*conditions)
        )
        or 0
    )
    rows = db.execute(
        select(Appeal, Application)
        .join(Application, Application.id == Appeal.application_id)
        .where(*conditions)
        .order_by(Appeal.created_at.desc(), Appeal.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    counts = {key: 0 for key in APPEAL_STATUSES}
    for key, count in db.execute(
        select(Appeal.status, func.count()).group_by(Appeal.status)
    ).all():
        if key in counts:
            counts[key] = int(count)
    counts["all"] = (
        db.scalar(select(func.count()).select_from(Appeal)) or 0
    )
    return {
        "items": [
            _admin_appeal_payload(appeal, application)
            for appeal, application in rows
        ],
        "total": int(total),
        "page": page,
        "page_size": page_size,
        "counts": counts,
    }


@router.get("/appeals/{appeal_id}")
def get_appeal(
    appeal_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
) -> dict:
    appeal, application = _appeal_or_404(db, appeal_id)
    return _admin_appeal_payload(appeal, application)


@router.post("/appeals/{appeal_id}/approve")
def approve_appeal(
    appeal_id: int,
    payload: AppealReasonRequest,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
) -> dict:
    return _decide_appeal(
        appeal_id, AppealStatus.approved.value, payload, request, db, admin
    )


@router.post("/appeals/{appeal_id}/reject")
def reject_appeal(
    appeal_id: int,
    payload: AppealReasonRequest,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
) -> dict:
    return _decide_appeal(
        appeal_id, AppealStatus.rejected.value, payload, request, db, admin
    )


@router.post("/appeals/{appeal_id}/decide")
def decide_appeal(
    appeal_id: int,
    payload: AppealDecideRequest,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
) -> dict:
    return _decide_appeal(
        appeal_id, payload.outcome, payload, request, db, admin
    )


@router.post("/applications/{application_id}/reopen")
def reopen_application(
    application_id: int,
    payload: ReopenRequest,
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
) -> dict:
    application = db.get(Application, application_id)
    if application is None:
        raise HTTPException(status_code=404, detail="Application not found.")
    current_status = canonical_status(application.status)
    if current_status != CanonicalStatus.rejected.value:
        raise HTTPException(
            status_code=409, detail="Only a rejected application can be reopened."
        )
    if appeal_service.active_run(db, application.id) is not None:
        raise HTTPException(
            status_code=409, detail="Checks are already running on this application."
        )
    safe_comment = str(redact_value(" ".join(payload.comment.split())))
    status_entry = change_status(
        application,
        CanonicalStatus.reverification_pending,
        admin,
        f"Application reopened by admin: {safe_comment}",
    )
    write_audit(
        db,
        action="application.reopened",
        entity_type="application",
        entity_id=application.id,
        application_id=application.id,
        actor_id=admin.id,
        actor_email=admin.email,
        detail={
            "reference": application.reference,
            "previous_status": current_status,
            "comment": safe_comment,
        },
        request=request,
    )
    if status_entry is not None:
        notify_status_change(db, application, history=status_entry)
    db.commit()
    return {
        "application_id": application.id,
        "status": canonical_status(application.status),
        "previous_status": current_status,
        "comment": safe_comment,
        "reopened_by_email": admin.email,
    }


@router.get("/students", response_model=list[dict])
def students(db: Session = Depends(get_db), _: User = Depends(require_admin)) -> list[dict]:
    rows = db.scalars(select(User).where(User.role == Role.student.value).order_by(User.created_at.desc())).all()
    counts = dict(
        db.execute(
            select(Application.student_id, func.count()).group_by(Application.student_id)
        ).all()
    )
    return [
        {
            "id": user.id,
            "full_name": user.full_name,
            "email": user.email,
            "created_at": user.created_at.isoformat(),
            "applications": counts.get(user.id, 0),
        }
        for user in rows
    ]


@router.get("/audit")
def audit_log(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=30, ge=1, le=100),
    action: str | None = None,
    application_id: int | None = None,
) -> dict:
    statement = select(AuditLog)
    if action:
        statement = statement.where(AuditLog.action == action)
    if application_id:
        statement = statement.where(AuditLog.application_id == application_id)
    total = db.scalar(select(func.count()).select_from(statement.subquery())) or 0
    rows = db.scalars(
        statement.order_by(AuditLog.created_at.desc()).offset((page - 1) * page_size).limit(page_size)
    ).all()
    return {
        "total": total,
        "items": [
            {
                "id": row.id,
                "action": row.action,
                "entity_type": row.entity_type,
                "entity_id": row.entity_id,
                "application_id": row.application_id,
                "actor_email": row.actor_email,
                "detail": redact_value(row.detail or {}),
                "ip": row.ip,
                "created_at": row.created_at.isoformat(),
            }
            for row in rows
        ],
    }


@router.get("/document-access", response_model=AdminAccessPage)
def document_access_log(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
    document_id: int | None = None,
    user: str | None = Query(default=None, max_length=120),
    action: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    application_id: int | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> AdminAccessPage:
    if action and action not in ACCESS_ACTION_SET:
        raise HTTPException(status_code=422, detail="Unknown access action.")
    if date_from and date_to and date_from > date_to:
        raise HTTPException(
            status_code=422, detail="date_from must be on or before date_to."
        )

    conditions = []
    if document_id is not None:
        conditions.append(DocumentAccessLog.document_id == document_id)
    if application_id is not None:
        conditions.append(DocumentAccessLog.application_id == application_id)
    if action:
        conditions.append(DocumentAccessLog.action == action)
    if user and user.strip():
        term = user.strip()
        like = f"%{term}%"
        user_conditions = [
            DocumentAccessLog.user_name.ilike(like),
            DocumentAccessLog.user_email.ilike(like),
        ]
        if term.isdigit():
            user_conditions.append(DocumentAccessLog.user_id == int(term))
        conditions.append(or_(*user_conditions))
    if date_from is not None:
        conditions.append(
            DocumentAccessLog.created_at
            >= datetime.combine(date_from, time.min, tzinfo=timezone.utc)
        )
    if date_to is not None:
        conditions.append(
            DocumentAccessLog.created_at
            < datetime.combine(
                date_to + timedelta(days=1), time.min, tzinfo=timezone.utc
            )
        )

    statement = select(DocumentAccessLog).where(*conditions)
    total = db.scalar(select(func.count()).select_from(statement.subquery())) or 0
    rows = list(
        db.scalars(
            statement.order_by(
                DocumentAccessLog.created_at.desc(),
                DocumentAccessLog.id.desc(),
            )
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    )
    return AdminAccessPage(
        items=[AdminAccessEventOut.model_validate(row) for row in rows],
        total=total,
        page=page,
        page_size=page_size,
    )


def _run_headline(run: AccuracyRun) -> dict:
    summary = run.summary or {}
    return {
        "id": run.id,
        "dataset": run.dataset,
        "total_cases": run.total_cases,
        "status": summary.get("status", "completed"),
        "created_at": run.created_at.isoformat(),
        "field_accuracy": summary.get("field_accuracy"),
        "document_accuracy": (summary.get("documents") or {}).get("field_accuracy"),
        "mismatch_recall": (summary.get("mismatch") or {}).get("recall"),
        "photo_accuracy": (summary.get("photos") or {}).get("rule_accuracy"),
    }


@router.get("/accuracy")
def accuracy(db: Session = Depends(get_db), _: User = Depends(require_admin)) -> dict:
    runs = db.scalars(
        select(AccuracyRun)
        .order_by(AccuracyRun.created_at.desc(), AccuracyRun.id.desc())
        .limit(8)
    ).all()
    return {
        "latest": latest_run_summary(runs[0] if runs else None),
        "history": [_run_headline(run) for run in runs],
        "running": bool(runs and (runs[0].summary or {}).get("status") == "running"),
    }


@router.post("/accuracy/run", status_code=202)
def start_accuracy_run(
    background: BackgroundTasks,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
) -> dict:
    latest = db.scalar(select(AccuracyRun).order_by(AccuracyRun.id.desc()))
    if latest is not None and (latest.summary or {}).get("status") == "running":
        raise HTTPException(status_code=409, detail="An accuracy run is already in progress.")

    run = AccuracyRun(
        dataset=rules()["evaluation"]["dataset"],
        total_cases=0,
        summary={
            "status": "running",
            "started_at": datetime.now(timezone.utc).isoformat(),
        },
        report_md="",
        created_by=admin.id,
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    background.add_task(run_evaluation, run.id, admin.id)
    return {"id": run.id, "status": "running"}
