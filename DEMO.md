# Maatram Verify — three-minute demo

**Problem MH26-01 · Smart Admission Document Validation**

Applicants enter Classes 10, 11 and 12, attach mark sheets, a portrait and
supporting certificates, and the checker reads every file. It compares each
subject, measures the portrait, checks identity across documents, applies the
income, community and first-graduate rules, detects duplicates, and sends only
the exceptions to a person. Every decision comes from Tesseract,
OpenCV/Pillow, regex, rapidfuzz and fixed rules. **No generative model touches
a decision.**

---

## Before the demo (two minutes)

### Services

```powershell
# Terminal 1
cd backend
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

```powershell
# Terminal 2
cd frontend
npm run dev
```

Open the browser at `http://127.0.0.1:5173`.

### Two windows, two roles

| Window | Role | Sign in as |
| --- | --- | --- |
| A — normal Chrome | Admissions office | `admin@maatram.example` / `Admin@2026` |
| B — incognito | Applicant | `ananya@student.example` / `Student@2026` |

Keep Window A on **Admissions overview** and Window B on **Your applications**.
Use 100% zoom, hide bookmarks, and close DevTools. Leave a PDF viewer ready.

### Seeded state

The current database is already seeded. It holds **11 applications**, **10 open
review items** and one completed `synthetic-v2` accuracy run. Every seeded
application has its own synthetic identity and distinct documents; seeded
authenticity scores are **0.0 (low)** on every validated document (app 1
included after its live run), and every open item is a deterministic rule
failure, not an authenticity trigger. The queue order is priority first, then
arrival: **nine critical items (priority 20)** followed by **one standard
warning (priority 50)**. References are generated at seed time — read them from
the seed output or the UI; they are not fixed across re-seeds.

| # | Applicant | Portal account | Scenario | Seeded state |
| --- | --- | --- | --- | --- |
| 1 | Ananya Subramanian | Ananya | All valid — live run | Submitted — no run yet; passes live checks as `VERIFIED` |
| 2 | Karthik Sundaram | Ananya | Mark mismatch | Needs review — 3 mark mismatches (priority 20) |
| 3 | Rohan Kumaravel | Rohan | Bad photograph | Needs review — brightness 27/255 (priority 20) |
| 4 | Meera Venkatesan | Rohan | Missing subject | Needs review — Physics missing (priority 20) |
| 5 | Aditya Ranganathan | Ananya | Duplicate upload (same photo attached twice in this app) | Needs review — duplicate warning only (priority 50) |
| 6 | Nandini Jayaraman | Ananya | Income above the limit | Needs review — INR 320,000 (priority 20) |
| 7 | Rahul Chandran | Rohan | Expired income certificate | Needs review — more than twelve months old (priority 20) |
| 8 | Sneha Paramesh | Ananya | Aadhaar checksum failure | Needs review — Verhoeff failure (priority 20) |
| 9 | Varun Raghunathan | Rohan | Community name conflict | Needs review — certificate says Arjun Kumaravel (priority 20) |
| 10 | Lakshmi Sivakumar | Ananya | Class 11 vs Class 12 name | Needs review — Class 11 says Lakshmi Ramanathan (priority 20) |
| 11 | Diya Krishnan | Rohan | Cross-application reuse (deliberate) | Needs review — reuses Karthik's Class 12 register and Aadhaar (priority 20) |

The first row, Ananya Subramanian's all-valid application, is the clean record
used for the live run. The only intentional duplicates in the whole corpus are
application 5's repeated upload inside itself (warning) and application 11's
labelled reuse of application 2's Class 12 register number and Aadhaar number
(critical). Every other application has distinct document bytes and perceptual
hashes.

If the demo has been run before, restore this state without changing the
seeded applications or references:

```powershell
cd backend
.\.venv\Scripts\python.exe scripts\reset_demo.py
```

`reset_demo.py` returns application 1 to `SUBMITTED` (clearing its runs, OCR
cache, extracted marks and authenticity rows), reopens any decided review
items on the seeded applications, deletes rehearsal applications, unmarked
documents and their stored files and reuse hashes, and clears app-1/rehearsal
audit noise and document access history. Do **not** run `seed.py --reset`
immediately before a demo: it generates new references and clears the accuracy
run. If you seed a fresh clone, run `python scripts\seed.py --reset`, then
`python scripts\evaluate.py`, and use the references printed by the seed. The
reset script above keeps the references stable.

---

## Run of show

### 0:00–0:15 · The problem on one screen

**Window A · Admissions overview**

- Point at **11 applications**, **10 needs review**, **0 verified**, and the
  work queue on the right.
- Say: *“This is the admission desk before a person opens a single file. Eleven
  applications, ten exceptions. The checker has already read every mark sheet,
  certificate and photograph, compared every subject, checked identity across
  documents, and applied the income, community and first-graduate rules.
  Everything here is deterministic — OCR, image measurements and fixed
  thresholds. No language model guesses a mark.”*

### 0:15–0:45 · The applicant's side and the happy path

**Window B · Your applications**

- Open the first record, Ananya Subramanian's all-valid application (app 1).
- Click **Run checks**.
- While it runs, say: *“Magic bytes decide the real file type. The sheet is
  rendered at 300 DPI and read with Tesseract using three segmentation modes;
  the best-scoring read wins. Fields are found geometrically, subjects are
  normalised with aliases and fuzzy matching, and every mark is compared with
  the entered value. The portrait goes through nine checks: resolution, aspect,
  orientation, file size, format, brightness, sharpness, exposure and face
  presence.”*
- When the panel says **Verified**, say: *“Four of four marks match, the printed
  name, register and year match, and every photo rule passes. No reviewer
  needed. The report unlocks.”*
- Click **Validation report**. Open the PDF.
- Say: *“The report is built by ReportLab from the stored run and findings — not
  a generated narrative. It carries the verdict, per-document verdicts, entered
  versus read marks, the identity consistency matrix, the supporting-document
  sections, measured photo values and the method note.”*
- Close the PDF.

### 0:45–1:00 · Mark mismatch

**Window A · Review queue → open Mark mismatch (Karthik Sundaram)**

- Point at the three reasons in the decision panel.
- Say: *“Three critical mismatches: Mathematics, 85 entered against 88 read;
  Physics, 78 against 81; Chemistry, 81 against 78. English matches. The
  extracted table shows the OCR confidence and the exact signed difference.
  This is the case that must never be auto-approved.”*

### 1:00–1:15 · Bad photograph

**Back → open Bad photograph (Rohan Kumaravel)**

- Point at the brightness row.
- Say: *“All four marks match. The only failure is the photograph: brightness
  27 out of 255 against a floor of 55. The face is present but the image is too
  dark to confirm identity, so it is critical and goes to a person.”*

### 1:15–1:30 · Missing subject

**Back → open Missing subject (Meera Venkatesan)**

- Point at the Physics row in the marks table.
- Say: *“Three of three entered marks match, but Physics is missing from the
  sheet. One critical missing-subject finding — the completeness rule does not
  repeat the same gap twice.”*

### 1:30–1:50 · Review queue and the human decision

**Back → Review queue**

- Say: *“Everything the checker cannot clear lands here. Ten open items: nine
  critical, one warning. The duplicate photograph sits last at standard
  priority because a reused file is a warning, not a rejection; the deliberate
  cross-application reuse in app 11 is critical because it matches another
  application's register number and Aadhaar number.”*
- Open **Bad photograph** (Rohan Kumaravel) again.
- Type in **Decision note**: `Called the applicant; identity confirmed against the register.`
- Say: *“The reviewer resolves the exception. A note is required. Approving
  records the reviewer, time and note, and moves the application to Approved —
  not silently to Verified.”*
- Click **Approve record**. Point at the recorded decision and the queue
  counters: **nine open, one decided**.

### 1:50–2:20 · Accuracy

**Window A · Accuracy**

- Point at the four target cards: **Field extraction 100%**, **Document fields
  100%**, **Mismatch recall 100%**, **Photo rule accuracy 100%**.
- Say: *“This is the reproducible synthetic benchmark, run through the real
  pipeline. Thirty mark sheets — 24 Class 12 and 6 Class 11 — plus 12
  supporting documents and 11 labelled photo fixtures. Every subject row was
  found and every mark read exactly: 130 of 130. Supporting-document fields:
  52 of 52. Document-type classification: 42 of 42, shown as a confusion matrix
  so OCR and classifier errors stay separable. Mean OCR confidence 95.6%, under
  a second per sheet.”*
- Point at the confusion matrix and the supporting-document table.
- Scroll to **Authenticity and QR signals**. Say: *“The same run scores 60 paired authenticity samples: 30 tampered edits across six types and 30 clean samples covering varied layouts and fonts, phone-photo blur, recompression and slight rotation. Measured against the production review rule, 0 of 30 clean samples route — 0.0%, under the 10% target — and 6 of 30 tampered route for 20.0%: all 5 wrong-QR cards and 1 of 5 copy-move edits. The other four tamper types are 0 of 5. Indicator flags are secondary: metadata, error-level analysis, noise consistency and photo manipulation are labelled inactive in the synthetic benchmark with reasons, 60.6% of indicator evaluations are unreliable, and text consistency still flags 2 of 8 clean phone photos without routing. These are risk signals, not proof of forgery, so they never auto-reject; the page reports those weak spots instead of hiding them.”*
- Point at the per-sample table and calibration notes.
- Say: *“The evaluation uses the same routing and thresholds as production and writes the same numbers to `backend/reports/accuracy.md`. No real student document is used anywhere.”*

### 2:20–2:50 · Extra documents

**Back → open Income above the limit (Nandini Jayaraman)**

- Point at the annual-income row: **INR 320,000** against the **INR 250,000**
  limit. Say: *“This is a critical document finding, not a mark-sheet guess.”*

**Back → open Aadhaar checksum failure (Sneha Paramesh)**

- Point at **Aadhaar number XXXX XXXX 8799**.
- Say: *“The printed number fails the Verhoeff checksum. This is the only place
  the full number exists — encrypted at rest. The dashboard, API, PDF, logs and
  audit trail see only the last four.”*

**Back → open Class 11 vs Class 12 name (Lakshmi Sivakumar)**

- Scroll to the **Identity consistency matrix**. Point at Name: Class 12 says
  **Lakshmi Sivakumar** and matches; Class 11 says **Lakshmi Ramanathan** and
  does not.
- Say: *“The matrix compares the application, every mark sheet and every
  certificate. A father-name conflict is critical; an address difference is a
  warning. The Class 11 sheet, community certificate, expired income
  certificate, duplicate photo and labelled cross-application reuse are all in
  the same queue if the judges want to see them.”*

### 2:50–3:00 · Audit and close

**Click Audit log**

- Say: *“The decision is appended to the audit log with the application
  reference, reviewer and note. The log is read-only from the product. The same
  trail carries validation runs, uploads, sign-ins and report downloads.”*
- Close: *“Three hundred and ninety-five backend tests. Fernet encryption at
  rest, Aadhaar masking, role-based access, ownership checks and login rate
  limiting. Deterministic by design.”*

---

## If something slips

| Symptom | Fix |
| --- | --- |
| App 1 already has a run | `python scripts/reset_demo.py`, then reload |
| App 3 is already approved | `python scripts/reset_demo.py` |
| Queue counts differ | `python scripts/reset_demo.py` |
| Accuracy page is empty | `python scripts/evaluate.py`, then reload |
| Report button still disabled | The run is still polling; wait two seconds or reload |
| PDF does not open | Download it from the button; the API also serves it at `/api/applications/{id}/report.pdf` |
| Tesseract error | Confirm the installed Tesseract path is available to the backend, then restart uvicorn |
| Running long | Skip the Aadhaar and Class 11 extra documents; keep the income example and the matrix |

**After the demo:** run `python scripts/reset_demo.py` to restore app 1 to
`SUBMITTED`, reopen the approved review, and clear rehearsal applications,
files, reuse hashes and audit/access noise. The seeded applications, references
and accuracy run do not change.

---

## Honest limitations

- **Forensic authenticity indicators are risk signals, not proof of forgery.**
  Metadata, error-level analysis, noise consistency, copy-move, text consistency
  and photo manipulation are deterministic heuristics. On the 60-sample
  synthetic benchmark, production routing sends 0/30 clean samples (0.0%,
  target ≤ 10% met) and 6/30 tampered samples (20.0%) to review: wrong-QR 5/5
  and copy-moved region 1/5, the other four tamper types 0/5 each. Indicator
  evaluations are 60.6% unreliable; metadata, error-level analysis, noise
  consistency and photo manipulation are inactive in the synthetic benchmark,
  and text consistency flags 2/8 clean phone photos without routing. Weak
  spots are shown on the Accuracy page, not tuned away.
- **Seeded demo corpus is clean for the live run.** Application 1 (Ananya
  Subramanian) validates to `VERIFIED` with four of four subjects matching, no
  review item and no duplicate/reuse findings; all three of its documents score
  0.0 (low) on authenticity, and every validated seeded document does too.
  Every seeded application has its own synthetic identity and distinct documents; the only
  intentional duplicates are application 5's repeated photograph inside the
  same application (standard-priority warning) and application 11's labelled
  reuse of application 2's Class 12 register number and Aadhaar number
  (critical). Both behaviours are verified by the seed corpus and reset tests.
- **Safety valves and headroom.** `AUTHENTICITY_ENABLED=false` skips
  authenticity analysis and its review triggers; images above 25 MP are marked
  analysis unavailable and a 30-second per-run budget marks remaining documents
  skipped. A full seven-document check measured 10.5 s and 463.6 MB peak RSS
  against Render's 512 MB limit (about 48 MB headroom), so concurrent load
  should be tested.
- **No official Aadhaar QR service is connected.** The QR check only compares
  the decoded synthetic payload with the printed card fields. It does not verify
  a UIDAI signature or call any government service.
- Authenticity scores never auto-reject an application; uncertain cases go to
  `PENDING ADMIN REVIEW` for a human decision.

## Questions judges may ask

**Why not use an LLM?**
Marks must be repeatable and auditable. OCR confidence, pixel measurements and
thresholds produce the same result every run; an LLM can invent a mark or a
reason. No applicant data leaves the machine.

**How accurate is it?**
The reproducible synthetic evaluation covers 30 sheets across clean, noise,
blur, rotate, shadow and JPEG variants: 130/130 subject rows found, 130/130
marks exact, 18/18 injected mismatches found, 6/6 missing subjects found, 52/52
supporting-document fields exact, 42/42 document types classified, 20/20 photo
rule labels correct, 95.6% mean OCR confidence and under a second per sheet.
Authenticity adds 60 paired samples (30 tampered, 30 clean): production routing
flags 6/30 tampered (20.0%: wrong QR 5/5, copy-move 1/5) and 0/30 clean (0.0%,
target ≤ 10% met); 60.6% of indicator evaluations are unreliable and four
indicators are inactive in the benchmark. Treat those indicators as risk
signals, not proof.

**What if a PDF is uploaded?**
PyMuPDF renders up to 12 pages at 300 DPI; magic bytes decide whether the file
is a PDF, JPEG or PNG before any parser runs. Mark sheets, Aadhaar cards and
certificates all share the same multi-page path.

**Does it recognise faces?**
No. It detects that a usable face is present and measures the image. Identity is
checked from printed names, dates of birth, register numbers and examination
years. The photograph is a document-quality check, not biometric matching; the
duplicate hash catches reused files.

**How is Aadhaar protected?**
The full synthetic number is stored only in the encrypted `AadhaarRecord`.
Every other layer sees only the last four digits (for example
`XXXX XXXX 8799`); the checksum and QR are evaluated inside the validator
before the number is discarded from the response. No real Aadhaar number or
real document exists in this repository.

**What is production-hardening work?**
College ERP integration, more board layouts and languages, consent/retention
policy, and liveness or anti-spoofing if photographs become part of identity
verification. The correction workflow is already admin-only, audited and
re-runs validation with corrections preserved.

**Where are the security controls?**
JWT auth with bcrypt hashes, student/admin RBAC and ownership checks on every
record, Fernet-encrypted uploads and Aadhaar numbers at rest, magic-byte
validation, a login rate limit, `no-store` on report downloads, and an
append-only audit trail for sign-ins, uploads, validation runs, downloads and
review decisions.
