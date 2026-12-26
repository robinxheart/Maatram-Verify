"""Restore the demo corpus after a run of DEMO.md.

The three-minute walkthrough changes app 1 (validated and its report
downloaded) and decides one review item. Rehearsals can also leave extra
applications, uploaded files and reuse-hash rows behind. This script:

* deletes rehearsal applications, extra documents and their stored files;
* deletes reuse hashes that belong to removed records or app 1;
* clears app 1's runs, OCR/Aadhaar/QR/authenticity rows and returns it to
  ``submitted``;
* reopens decided review items on the remaining seeded applications;
* removes app-1 and rehearsal audit noise and clears document access history.

The seeded applications, their references, documents, runs and review items
stay untouched, so the references remain stable between rehearsals.

Usage:
    python scripts/reset_demo.py
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import delete, func, or_, select  # noqa: E402

from app.db.session import SessionLocal  # noqa: E402
from app.models.access_log import DocumentAccessLog  # noqa: E402
from app.models.application import Application  # noqa: E402
from app.models.document import DocumentReuseHash  # noqa: E402
from app.models.enums import CanonicalStatus, ReviewStatus  # noqa: E402
from app.models.review import AuditLog, ReviewItem  # noqa: E402
from app.services import storage  # noqa: E402
from app.services.status import change_status  # noqa: E402

SEEDED_MARKER = "seeded-demo"
SEEDED_DOCUMENT_KEY = "_seeded"


def _is_seeded_document(document) -> bool:
    return isinstance(document.classification, dict) and (
        document.classification.get(SEEDED_DOCUMENT_KEY) is True
    )


def main() -> int:
    db = SessionLocal()
    try:
        clean = db.get(Application, 1)
        if clean is None:
            print("Application 1 is missing; run scripts/seed.py --reset first.")
            return 1

        all_apps = list(
            db.scalars(select(Application).order_by(Application.id)).all()
        )
        seeded_apps = [app for app in all_apps if app.notes == SEEDED_MARKER]
        marker_mode = bool(seeded_apps)

        removed_apps: list[Application] = []
        unmarked_docs = []
        if marker_mode:
            removed_apps = [
                app
                for app in all_apps
                if app.id != clean.id and app.notes != SEEDED_MARKER
            ]
            removed_app_ids = {app.id for app in removed_apps}
            preserved_apps = [
                app for app in all_apps if app.id not in removed_app_ids
            ]
            marked_docs_exist = any(
                _is_seeded_document(document)
                for app in preserved_apps
                for document in app.documents
            )
            if marked_docs_exist:
                unmarked_docs = [
                    document
                    for app in preserved_apps
                    for document in app.documents
                    if not _is_seeded_document(document)
                ]
        else:
            removed_app_ids = set()
            preserved_apps = list(all_apps)

        removed_docs = [
            document for app in removed_apps for document in list(app.documents)
        ]
        docs_to_delete = {
            document.id: document
            for document in [*removed_docs, *unmarked_docs]
        }
        removed_doc_ids = set(docs_to_delete)
        clean_docs = [
            document
            for document in list(clean.documents)
            if document.id not in removed_doc_ids
        ]

        # Delete review rows before runs because review_items.run_id references
        # validation_runs.id without a cascade rule.
        review_rows = 0
        if clean.review_item is not None:
            clean.review_item = None
            review_rows += 1
        for app in removed_apps:
            if app.review_item is not None:
                app.review_item = None
                review_rows += 1
        db.flush()

        clean_runs = list(clean.runs)
        clean.runs.clear()
        for app in removed_apps:
            app.runs.clear()
        db.flush()

        ocr_rows = 0
        extracted_rows = 0
        aadhaar_rows = 0
        qr_rows = 0
        authenticity_rows = 0
        for document in clean_docs:
            if document.ocr_result is not None:
                document.ocr_result = None
                ocr_rows += 1
            marks = list(document.extracted_marks)
            if marks:
                document.extracted_marks.clear()
                extracted_rows += len(marks)
            if document.aadhaar_record is not None:
                document.aadhaar_record = None
                aadhaar_rows += 1
            if document.qr_result is not None:
                document.qr_result = None
                qr_rows += 1
            if document.authenticity is not None:
                document.authenticity = None
                authenticity_rows += 1

        reuse_doc_ids = removed_doc_ids | {document.id for document in clean_docs}
        reuse_conditions = [DocumentReuseHash.application_id == clean.id]
        if removed_app_ids:
            reuse_conditions.append(
                DocumentReuseHash.application_id.in_(removed_app_ids)
            )
        if reuse_doc_ids:
            reuse_conditions.append(
                DocumentReuseHash.document_id.in_(reuse_doc_ids)
            )
        reuse_rows = (
            db.execute(
                delete(DocumentReuseHash).where(or_(*reuse_conditions))
            ).rowcount
            or 0
        )

        for document in docs_to_delete.values():
            storage.delete_document_file(document)
        for document in unmarked_docs:
            db.delete(document)
        db.flush()

        for app in removed_apps:
            db.delete(app)
        db.flush()

        change_status(
            clean,
            CanonicalStatus.submitted,
            "system",
            "Demo reset returned the application to submitted.",
            force=True,
        )

        reopened = 0
        for application in preserved_apps:
            if application.id == clean.id:
                continue
            item = application.review_item
            if item is None or item.status not in (
                ReviewStatus.approved.value,
                ReviewStatus.rejected.value,
            ):
                continue
            item.status = ReviewStatus.open.value
            item.decision_comment = None
            item.decided_by = None
            item.decided_at = None
            item.assigned_to = None
            change_status(
                application,
                CanonicalStatus.pending_admin_review,
                "system",
                "Demo reset reopened the review item.",
                force=True,
            )
            reopened += 1

        audit_conditions = [AuditLog.application_id == clean.id]
        if removed_app_ids:
            audit_conditions.append(AuditLog.application_id.in_(removed_app_ids))
            audit_conditions.append(
                (AuditLog.entity_type == "application")
                & AuditLog.entity_id.in_(removed_app_ids)
            )
        if removed_doc_ids:
            audit_conditions.append(
                (AuditLog.entity_type == "document")
                & AuditLog.entity_id.in_(removed_doc_ids)
            )
        app_audit = db.execute(
            delete(AuditLog).where(or_(*audit_conditions))
        ).rowcount
        review_audit = db.execute(
            delete(AuditLog).where(
                AuditLog.action.in_(("review.approved", "review.rejected"))
            )
        ).rowcount
        downloads = db.execute(
            delete(AuditLog).where(AuditLog.action == "report.downloaded")
        ).rowcount
        logins = db.execute(
            delete(AuditLog).where(AuditLog.action == "auth.login")
        ).rowcount
        access_noise = db.execute(delete(DocumentAccessLog)).rowcount

        db.commit()

        storage_root = storage.storage_root()
        for app_id in removed_app_ids:
            shutil.rmtree(storage_root / str(app_id), ignore_errors=True)
        for app in preserved_apps:
            folder = storage_root / str(app.id)
            if folder.is_dir() and not any(folder.iterdir()):
                folder.rmdir()

        open_items = (
            db.scalar(
                select(func.count())
                .select_from(ReviewItem)
                .where(ReviewItem.status == ReviewStatus.open.value)
            )
            or 0
        )
        print(
            "Reset demo:",
            f"app 1 {clean.reference} back to submitted",
            f"({len(clean_runs)} run(s), {ocr_rows} OCR cache row(s), "
            f"{extracted_rows} extracted row(s), {aadhaar_rows} Aadhaar row(s), "
            f"{qr_rows} QR row(s), {authenticity_rows} authenticity row(s) removed)",
        )
        if removed_apps or docs_to_delete:
            print(
                "Rehearsal cleanup:",
                f"{len(removed_apps)} application(s), {len(docs_to_delete)} document(s), "
                f"{reuse_rows} reuse-hash row(s), {review_rows} review row(s) removed",
            )
        elif reuse_rows or review_rows:
            print(
                "Rehearsal cleanup:",
                f"{reuse_rows} reuse-hash row(s), {review_rows} review row(s) removed",
            )
        if reopened:
            print(f"Reopened {reopened} decided review item(s); {reopened} decision(s) cleared")
        print(
            "Audit noise removed:",
            f"{app_audit} app entries, {review_audit} review entries,",
            f"{downloads} downloads, {logins} sign-ins",
        )
        print(f"Document access history cleared: {access_noise} entries")
        print(
            f"Demo state ready. The review queue should show {open_items} open item(s)."
        )
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
