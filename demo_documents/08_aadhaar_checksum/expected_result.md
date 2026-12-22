# 08 · Aadhaar number fails the Verhoeff checksum

> All names, institutions, numbers and documents in this folder are fictional. The images are synthetic drawings and are not valid identity or education records.

## What this scenario demonstrates

The Aadhaar number has the right shape and a matching QR payload but deliberately fails the Verhoeff check digit. The validator must reject it without changing its behaviour.

## Entered application values

- **Applicant:** Sneha Ramesh
- **Date of birth:** 2008-01-30
- **Father's name:** Ramesh Babu
- **Mother's name:** Anitha Babu
- **Phone:** +91 90000 00008
- **Address:** 12, Rose Garden, Erode 638001
- **Orphan:** No
- **First graduate:** No

The complete field-by-field form order is in [`form_values.txt`](form_values.txt).

## Uploaded documents

| File | Printed values |
| --- | --- |
| profile.jpg | Drawn illustration; 480 × 600 px; sample band at the foot. |
| aadhaar.jpg | Name Sneha Ramesh; DOB 2008-01-30; number 1078 7792 0039; QR carries the same number. |
| marksheet_10.jpg | Name Sneha Ramesh; register KSB2024A7008; session 2024; Mathematics 90, Science 87, Social Science 84, English 88, Tamil 85. |
| marksheet_11.jpg | Name Sneha Ramesh; register NHS2025A8008; session 2025; Mathematics 85, English 88, Physics 82, Chemistry 80, Computer Science 86. |
| marksheet_12.jpg | Name Sneha Ramesh; register NHS2026A9008; session 2026; Mathematics 89, English 86, Physics 84, Chemistry 82, Computer Science 87. |

Each file above is present in both `clean/` and `scanlike/`. The scan-like variant has a 1–2° tilt, mild blur, light grain and uneven lighting; it is not a different document.

## Expected pipeline outcome

**Overall: fail.** 1 critical finding(s) and 1 warning(s) are expected.

| Category | Field | Result | Severity | Entered | Uploaded | Detail |
| --- | --- | --- | --- | --- | --- | --- |
| document | Aadhaar number | fail | critical | — | XXXX XXXX 0039 | The printed Aadhaar number failed the Verhoeff checksum. |
| ocr | Aadhaar reading | pending | warning | — | aadhaar.jpg | The printed Aadhaar number XXXX XXXX 0039 failed the Verhoeff checksum. |

### Summary

| Measure | clean | scanlike |
| --- | --- | --- |
| Overall | fail | fail |
| Critical findings | 1 | 1 |
| Warnings | 1 | 1 |
| Matched subject marks | 15 | 15 |
| Mismatched marks | 0 | 0 |
| Missing subjects | 0 | 0 |
| Subjects on sheet | 15 | 15 |

## Notes for the presenter

- The printed number starts with 1 and has 12 digits.
- The QR payload is the same invalid number, so the QR check itself matches.

## Machine-readable expectation

The verifier reads the JSON block below and compares it with the real validation run. `findings` lists every finding whose severity is `critical` or `warning`; informational findings are not listed.

```json expected-result
{
  "scenario": "08_aadhaar_checksum",
  "variants": {
    "clean": {
      "overall": "fail",
      "critical": 1,
      "warnings": 1,
      "matched": 15,
      "mismatched": 0,
      "missing": 0,
      "extra": 0,
      "subjects_on_sheet": 15,
      "findings": [
        {
          "category": "document",
          "field": "Aadhaar number",
          "result": "fail",
          "severity": "critical",
          "uploaded_value": "XXXX XXXX 0039",
          "detail": "The printed Aadhaar number failed the Verhoeff checksum."
        },
        {
          "category": "ocr",
          "field": "Aadhaar reading",
          "result": "pending",
          "severity": "warning",
          "uploaded_value": "aadhaar.jpg",
          "detail": "The printed Aadhaar number XXXX XXXX 0039 failed the Verhoeff checksum."
        }
      ]
    },
    "scanlike": {
      "overall": "fail",
      "critical": 1,
      "warnings": 1,
      "matched": 15,
      "mismatched": 0,
      "missing": 0,
      "extra": 0,
      "subjects_on_sheet": 15,
      "findings": [
        {
          "category": "document",
          "field": "Aadhaar number",
          "result": "fail",
          "severity": "critical",
          "uploaded_value": "XXXX XXXX 0039",
          "detail": "The printed Aadhaar number failed the Verhoeff checksum."
        },
        {
          "category": "ocr",
          "field": "Aadhaar reading",
          "result": "pending",
          "severity": "warning",
          "uploaded_value": "aadhaar.jpg",
          "detail": "The printed Aadhaar number XXXX XXXX 0039 failed the Verhoeff checksum."
        }
      ]
    }
  }
}
```
