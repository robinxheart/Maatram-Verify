# Phase 1 plan: document privacy and access history

Baseline: backend 143 tests pass; frontend builds.

## Decisions
- Student: can preview own documents (server-made downscaled JPEG, first PDF page only, never the original bytes, headers Cache-Control: no-store and Content-Disposition: inline, no download button). Can see own extracted values (Aadhaar masked, no confidence or internal fields). Can replace documents.
- Admin: can view and download originals (GET /file, ?download=1 for download), all logged.
- Aadhaar preview: re-run OCR for word boxes, mask the 12-digit number except the last 4. If the region is not found confidently, return an inline SVG "Preview hidden for privacy." with header X-Preview-Hidden: true.
- Table document_access_log: user id, name/email/role snapshot, document, action (preview, view, download, replace, correct-value, delete, denied), time, IP, user agent, sanitized filename. No cascading foreign keys. No document contents. Commit denied rows before raising 401/403.
- Student access history: authorised accesses only; action, date and time, role label ("Maatram reviewer" or "You"). No admin names, IPs, user ids or denied attempts. Admin sees everything.
- Student responses use separate allow-list Pydantic schemas. Student upload response omits classification and duplicate_of_id. Student finding omits confidence and meta. Student extracted marks omit confidence. Student run summary omits engine, ocr_confidence, similarity, classification, confidence, meta. Student detail omits the "review" key. Keep the safe summary fields (verdict, counts, photo_metrics, identity_matrix, documents).
- FERNET_KEY is required in all environments (no auto-generation). conftest.py sets an explicit test key: base64.urlsafe_b64encode(b"0" * 32).decode(). Existing uploads in backend/data decrypt with backend/data/dev_fernet.key; local runs need FERNET_KEY set.
- Migrations: schema_migrations table, additive 0001_document_access_log, SQLite backup (sqlite3 backup API) before pending migrations, idempotent. Test against a copy of the old seeded DB (12 applications, 33 documents, 3 users).
- Preview settings in rules.yaml: preview.max_dimension, jpeg_quality, pdf_dpi, aadhaar_min_word_confidence, aadhaar_max_gap_factor, mask_padding.
- Redact full Aadhaar in the PDF report (reports/pdf.py) and in audit log details (services/audit.py).
- Endpoints: GET /api/documents/{id}/preview, GET /api/documents/{id}/extracted, admin-only GET /api/documents/{id}/file, GET /api/applications/{id}/document-access (role-aware), GET /api/admin/document-access (filters: document_id, user, action, date_from, date_to, application_id, page, page_size). Log denied attempts on application, report and document routes.
- Old tests to update to the new contract: test_uploads.py (student /file now denied), test_documents_phase2.py, test_reviews.py, test_corrections.py, test_validation_api.py, test_report.py.
- Frontend: AccessHistoryPanel, admin DocumentAccessPage with nav and route, role-aware DocumentsPanel, optional internal fields in api.ts.