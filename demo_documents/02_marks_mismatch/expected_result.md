# 02 · One mark does not match the sheet

> All names, institutions, numbers and documents in this folder are fictional. The images are synthetic drawings and are not valid identity or education records.

## What this scenario demonstrates

The applicant entered Physics 78 but the Class 12 mark sheet reads 81. The rest of the application is clean, so the only critical finding is the Physics mismatch.

## Entered application values

- **Applicant:** Meera Balakrishnan
- **Date of birth:** 2008-02-09
- **Father's name:** Balakrishnan Iyer
- **Mother's name:** Sridevi Iyer
- **Phone:** +91 90000 00002
- **Address:** 7/3, Lake View Street, Coimbatore 641012
- **Orphan:** No
- **First graduate:** No

The complete field-by-field form order is in [`form_values.txt`](form_values.txt).

## Uploaded documents

| File | Printed values |
| --- | --- |
| profile.jpg | Drawn illustration; 480 × 600 px; sample band at the foot. |
| marksheet_10.jpg | Name Meera Balakrishnan; register KSB2023A7002; session 2023; Mathematics 88, Science 82, Social Science 79, English 85, Tamil 80. |
| marksheet_11.jpg | Name Meera Balakrishnan; register NHS2024A8002; session 2024; Mathematics 79, English 84, Physics 81, Chemistry 78, Computer Science 86. |
| marksheet_12.jpg | Name Meera Balakrishnan; register NHS2025A9002; session 2025; Mathematics 85, English 92, Physics 81, Chemistry 78, Computer Science 83. |

Each file above is present in both `clean/` and `scanlike/`. The scan-like variant has a 1–2° tilt, mild blur, light grain and uneven lighting; it is not a different document.

## Expected pipeline outcome

**Overall: fail.** 1 critical finding(s) and 0 warning(s) are expected.

| Category | Field | Result | Severity | Entered | Uploaded | Detail |
| --- | --- | --- | --- | --- | --- | --- |
| mark | Physics | mismatch | critical | 78 | 81 | Entered 78 but the sheet reads 81 (difference +3). |

### Summary

| Measure | clean | scanlike |
| --- | --- | --- |
| Overall | fail | fail |
| Critical findings | 1 | 1 |
| Warnings | 0 | 0 |
| Matched subject marks | 14 | 14 |
| Mismatched marks | 1 | 1 |
| Missing subjects | 0 | 0 |
| Subjects on sheet | 15 | 15 |

## Notes for the presenter

- Entered Physics 78 · uploaded sheet Physics 81.
- Only Class 12 differs; Classes 10 and 11 match exactly.

## Machine-readable expectation

The verifier reads the JSON block below and compares it with the real validation run. `findings` lists every finding whose severity is `critical` or `warning`; informational findings are not listed.

```json expected-result
{
  "scenario": "02_marks_mismatch",
  "variants": {
    "clean": {
      "overall": "fail",
      "critical": 1,
      "warnings": 0,
      "matched": 14,
      "mismatched": 1,
      "missing": 0,
      "extra": 0,
      "subjects_on_sheet": 15,
      "findings": [
        {
          "category": "mark",
          "field": "Physics",
          "result": "mismatch",
          "severity": "critical",
          "entered_value": "78",
          "uploaded_value": "81",
          "measured_value": "81",
          "required_value": "78",
          "difference": 3.0,
          "detail": "Entered 78 but the sheet reads 81 (difference +3)."
        }
      ]
    },
    "scanlike": {
      "overall": "fail",
      "critical": 1,
      "warnings": 0,
      "matched": 14,
      "mismatched": 1,
      "missing": 0,
      "extra": 0,
      "subjects_on_sheet": 15,
      "findings": [
        {
          "category": "mark",
          "field": "Physics",
          "result": "mismatch",
          "severity": "critical",
          "entered_value": "78",
          "uploaded_value": "81",
          "measured_value": "81",
          "required_value": "78",
          "difference": 3.0,
          "detail": "Entered 78 but the sheet reads 81 (difference +3)."
        }
      ]
    }
  }
}
```
