# 07 · Income certificate older than twelve months

> All names, institutions, numbers and documents in this folder are fictional. The images are synthetic drawings and are not valid identity or education records.

## What this scenario demonstrates

The income amount is within the limit, but the certificate was issued on 15/03/2025 and expired before today. The issue-date rule must fail.

## Entered application values

- **Applicant:** Vikram Chandran
- **Date of birth:** 2007-10-11
- **Father's name:** Chandran Nair
- **Mother's name:** Radha Nair
- **Phone:** +91 90000 00007
- **Address:** 44, Hill View Colony, Vellore 632001
- **Orphan:** No
- **First graduate:** No

The complete field-by-field form order is in [`form_values.txt`](form_values.txt).

## Uploaded documents

| File | Printed values |
| --- | --- |
| profile.jpg | Drawn illustration; 480 × 600 px; sample band at the foot. |
| income.jpg | Certificate INC/2025/0315; annual income INR 2,00,000; issue date 15/03/2025. |
| marksheet_10.jpg | Name Vikram Chandran; register KSB2024A7007; session 2024; Mathematics 74, Science 72, Social Science 69, English 76, Tamil 70. |
| marksheet_11.jpg | Name Vikram Chandran; register NHS2025A8007; session 2025; Mathematics 70, English 73, Physics 68, Chemistry 66, Computer Science 74. |
| marksheet_12.jpg | Name Vikram Chandran; register NHS2026A9007; session 2026; Mathematics 78, English 76, Physics 74, Chemistry 72, Computer Science 77. |

Each file above is present in both `clean/` and `scanlike/`. The scan-like variant has a 1–2° tilt, mild blur, light grain and uneven lighting; it is not a different document.

## Expected pipeline outcome

**Overall: fail.** 1 critical finding(s) and 0 warning(s) are expected.

| Category | Field | Result | Severity | Entered | Uploaded | Detail |
| --- | --- | --- | --- | --- | --- | --- |
| document | Issue date | fail | critical | — | 2025-03-15 | The income certificate expired on 2026-03-15. Only certificates issued in the last 12 months are accepted. |

### Summary

| Measure | clean | scanlike |
| --- | --- | --- |
| Overall | fail | fail |
| Critical findings | 1 | 1 |
| Warnings | 0 | 0 |
| Matched subject marks | 15 | 15 |
| Mismatched marks | 0 | 0 |
| Missing subjects | 0 | 0 |
| Subjects on sheet | 15 | 15 |

## Notes for the presenter

- The amount is below the limit; only the issue date is stale.

## Machine-readable expectation

The verifier reads the JSON block below and compares it with the real validation run. `findings` lists every finding whose severity is `critical` or `warning`; informational findings are not listed.

```json expected-result
{
  "scenario": "07_income_expired",
  "variants": {
    "clean": {
      "overall": "fail",
      "critical": 1,
      "warnings": 0,
      "matched": 15,
      "mismatched": 0,
      "missing": 0,
      "extra": 0,
      "subjects_on_sheet": 15,
      "findings": [
        {
          "category": "document",
          "field": "Issue date",
          "result": "fail",
          "severity": "critical",
          "uploaded_value": "2025-03-15",
          "measured_value": "expired 2026-03-15",
          "required_value": "issued within the last 12 months",
          "detail": "The income certificate expired on 2026-03-15. Only certificates issued in the last 12 months are accepted."
        }
      ]
    },
    "scanlike": {
      "overall": "fail",
      "critical": 1,
      "warnings": 0,
      "matched": 15,
      "mismatched": 0,
      "missing": 0,
      "extra": 0,
      "subjects_on_sheet": 15,
      "findings": [
        {
          "category": "document",
          "field": "Issue date",
          "result": "fail",
          "severity": "critical",
          "uploaded_value": "2025-03-15",
          "measured_value": "expired 2026-03-15",
          "required_value": "issued within the last 12 months",
          "detail": "The income certificate expired on 2026-03-15. Only certificates issued in the last 12 months are accepted."
        }
      ]
    }
  }
}
```
