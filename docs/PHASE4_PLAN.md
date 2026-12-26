# Phase 4 plan: eligibility, automatic decisions, correction, appeal (senior's decisions)

## Academic rules
- Qualifying class: Class 12 (setting qualifying_class). Percentage = total obtained / total maximum x 100 over ALL prescribed subjects of that class, language subjects included, using each subject's own maximum. Keep decimals. Never round before comparing: 79.99 is below 80. Display two decimals but never round across the threshold.
- Minimum percentage: 80 (setting, mandatory).
- Verified marks: OCR confidence at or above the configured threshold AND OCR value equals the entered value (or an admin correction). Entered differs from OCR -> CORRECTION REQUIRED naming the subjects; no approve or reject decision until resolved. Low OCR confidence -> PENDING ADMIN REVIEW.
- Academic group (Bio-Maths, Computer Science, Pure Science, Commerce, Arts) detected from subjects with a config table. Unknown or ambiguous -> PENDING ADMIN REVIEW.
- Mandatory subjects per academic group and per course live in settings, each with official_confirmed. Seed only rules labelled SAMPLE.

## Decisions
- Auto-approve (AUTO_APPROVE_ENABLED, default on) -> APPROVED only when ALL pass: percentage at least the minimum on verified marks; mandatory subjects present; OCR-verified marks; identity consistent; photo ok; no QR mismatch, cross-application duplicate or corroborated authenticity flag; no open findings; income within the limit. Anything uncertain, incomplete or suspicious -> PENDING ADMIN REVIEW. Income above the limit -> PENDING ADMIN REVIEW, never rejection.
- Auto-reject (AUTO_REJECT_ENABLED, default on) -> final REJECTED only for: percentage below the minimum on verified marks, or a missing mandatory subject whose rule has official_confirmed=true. NEVER for: income, priority claims, authenticity, QR, duplicates, low OCR confidence, unknown group, identity or name differences.
- Reasons are stored in English and Tamil (rule id, required value, found value), plain language for students. Admins see the full rule trace.
- Every decision is stored (outcome, rule trace, settings version, decided_by system or admin). Admin overrides need a mandatory comment and are audit logged.
- Settings are DB-backed with defaults from rules.yaml, admin-editable, versioned; every change needs a comment and is audit logged.

## Correction and appeal
- Student can edit entered values and re-upload documents before a final decision, and during the appeal window after a rejection. "Request reverification" -> REVERIFICATION PENDING -> PROCESSING -> new run. Nothing is overwritten; runs are kept.
- Appeal window 7 days from the rejection time (setting). REJECTED -> APPEAL PENDING -> APPROVED, or REJECTED (appeal decided) with a mandatory admin reason. After the window, no new appeals; an admin may reopen with a mandatory comment (audit logged). Show the deadline to the student.
- Notifications now emitted: approved, rejected (reason and deadline), correction requested, appeal received (student), new appeal (admin), appeal decision.

## Fairness
- Orphan, single-parent, first-generation, differently abled and transgender details are optional, consent-based, used only for priority and fair processing. They never cause rejection or suspicion, are hidden from other users, notifications and the chatbot.
- No parent names or documents required from orphan or single-parent applicants; accept guardian or institution documents; unclear cases go to review or correction.
- A gender field difference, or a name difference a name-change document could explain, goes to review or correction, never to mismatch, suspicion or rejection.

## General
- Student responses stay allow-list serialised (no internal fields). Deterministic rules only. Additive migrations only. Existing tests updated only where this plan changes the contract (entered vs OCR mismatch now gives CORRECTION REQUIRED instead of review).