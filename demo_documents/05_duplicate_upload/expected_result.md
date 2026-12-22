# 05 · Class 12 sheet attached in the Class 11 slot

> All names, institutions, numbers and documents in this folder are fictional. The images are synthetic drawings and are not valid identity or education records.

## What this scenario demonstrates

The same bytes are uploaded as both the Class 11 and Class 12 mark sheet. The duplicate check must warn, and the Class 11 examination year (2024 on the form) differs from the sheet (2025).

## Entered application values

- **Applicant:** Naveen Ponnusamy
- **Date of birth:** 2007-09-17
- **Father's name:** Ponnusamy Devar
- **Mother's name:** Malathi Devar
- **Phone:** +91 90000 00005
- **Address:** 31, Market Street, Salem 636001
- **Orphan:** No
- **First graduate:** No

The complete field-by-field form order is in [`form_values.txt`](form_values.txt).

## Uploaded documents

| File | Printed values |
| --- | --- |
| profile.jpg | Drawn illustration; 480 × 600 px; sample band at the foot. |
| marksheet_10.jpg | Name Naveen Ponnusamy; register KSB2023A7005; session 2023; Mathematics 91, Science 89, Social Science 86, English 90, Tamil 88. |
| marksheet_11.jpg | Name Naveen Ponnusamy; register NHS2025A9005; session 2024; Mathematics 88, English 92, Physics 85, Chemistry 83, Computer Science 90. Byte-for-byte copy of the Class 12 upload. |
| marksheet_12.jpg | Name Naveen Ponnusamy; register NHS2025A9005; session 2025; Mathematics 88, English 92, Physics 85, Chemistry 83, Computer Science 90. |

Each file above is present in both `clean/` and `scanlike/`. The scan-like variant has a 1–2° tilt, mild blur, light grain and uneven lighting; it is not a different document.

## Expected pipeline outcome

**Overall: review.** 0 critical finding(s) and 2 warning(s) are expected.

| Category | Field | Result | Severity | Entered | Uploaded | Detail |
| --- | --- | --- | --- | --- | --- | --- |
| duplicate | Duplicate upload | fail | warning | — | marksheet_11.jpg | — |
| identity | Examination year | mismatch | warning | 2024 | 2025 | The year printed on the mark sheet differs from the application. |

### Summary

| Measure | clean | scanlike |
| --- | --- | --- |
| Overall | review | review |
| Critical findings | 0 | 0 |
| Warnings | 2 | 2 |
| Matched subject marks | 15 | 15 |
| Mismatched marks | 0 | 0 |
| Missing subjects | 0 | 0 |
| Subjects on sheet | 15 | 15 |

## Notes for the presenter

- Class 11 and Class 12 uploads are byte-for-byte identical.
- Class 11 form register number matches the copied sheet; only the exam year differs.

## Machine-readable expectation

The verifier reads the JSON block below and compares it with the real validation run. `findings` lists every finding whose severity is `critical` or `warning`; informational findings are not listed.

```json expected-result
{
  "scenario": "05_duplicate_upload",
  "variants": {
    "clean": {
      "overall": "review",
      "critical": 0,
      "warnings": 2,
      "matched": 15,
      "mismatched": 0,
      "missing": 0,
      "extra": 0,
      "subjects_on_sheet": 15,
      "findings": [
        {
          "category": "duplicate",
          "field": "Duplicate upload",
          "result": "fail",
          "severity": "warning",
          "uploaded_value": "marksheet_11.jpg"
        },
        {
          "category": "identity",
          "field": "Examination year",
          "result": "mismatch",
          "severity": "warning",
          "entered_value": "2024",
          "uploaded_value": "2025",
          "detail": "The year printed on the mark sheet differs from the application."
        }
      ]
    },
    "scanlike": {
      "overall": "review",
      "critical": 0,
      "warnings": 2,
      "matched": 15,
      "mismatched": 0,
      "missing": 0,
      "extra": 0,
      "subjects_on_sheet": 15,
      "findings": [
        {
          "category": "duplicate",
          "field": "Duplicate upload",
          "result": "fail",
          "severity": "warning",
          "uploaded_value": "marksheet_11.jpg"
        },
        {
          "category": "identity",
          "field": "Examination year",
          "result": "mismatch",
          "severity": "warning",
          "entered_value": "2024",
          "uploaded_value": "2025",
          "detail": "The year printed on the mark sheet differs from the application."
        }
      ]
    }
  }
}
```
