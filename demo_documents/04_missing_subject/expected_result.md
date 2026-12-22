# 04 · Physics missing from the Class 12 sheet

> All names, institutions, numbers and documents in this folder are fictional. The images are synthetic drawings and are not valid identity or education records.

## What this scenario demonstrates

The form enters Physics 76, but the uploaded Class 12 sheet has no Physics row. The comparison must report one critical missing subject.

## Entered application values

- **Applicant:** Divya Sundaram
- **Date of birth:** 2008-08-03
- **Father's name:** Sundaram Pillai
- **Mother's name:** Vasanthi Pillai
- **Phone:** +91 90000 00004
- **Address:** 5, Green Park, Trichy 620001
- **Orphan:** No
- **First graduate:** No

The complete field-by-field form order is in [`form_values.txt`](form_values.txt).

## Uploaded documents

| File | Printed values |
| --- | --- |
| profile.jpg | Drawn illustration; 480 × 600 px; sample band at the foot. |
| marksheet_10.jpg | Name Divya Sundaram; register KSB2023A7004; session 2023; Mathematics 83, Science 80, Social Science 77, English 82, Tamil 79. |
| marksheet_11.jpg | Name Divya Sundaram; register NHS2024A8004; session 2024; Mathematics 78, English 81, Physics 76, Chemistry 74, Computer Science 80. |
| marksheet_12.jpg | Name Divya Sundaram; register NHS2025A9004; session 2025; Mathematics 86, English 81, Chemistry 79, Computer Science 82. |

Each file above is present in both `clean/` and `scanlike/`. The scan-like variant has a 1–2° tilt, mild blur, light grain and uneven lighting; it is not a different document.

## Expected pipeline outcome

**Overall: fail.** 1 critical finding(s) and 0 warning(s) are expected.

| Category | Field | Result | Severity | Entered | Uploaded | Detail |
| --- | --- | --- | --- | --- | --- | --- |
| mark | Physics | missing_upload | critical | 76 | — | The subject entered on the application was not found on the mark sheet. |

### Summary

| Measure | clean | scanlike |
| --- | --- | --- |
| Overall | fail | fail |
| Critical findings | 1 | 1 |
| Warnings | 0 | 0 |
| Matched subject marks | 14 | 14 |
| Mismatched marks | 0 | 0 |
| Missing subjects | 1 | 1 |
| Subjects on sheet | 14 | 14 |

## Notes for the presenter

- Entered Class 12: Mathematics 86, English 81, Physics 76, Chemistry 79, Computer Science 82.
- Uploaded Class 12 sheet prints the same rows except Physics.

## Machine-readable expectation

The verifier reads the JSON block below and compares it with the real validation run. `findings` lists every finding whose severity is `critical` or `warning`; informational findings are not listed.

```json expected-result
{
  "scenario": "04_missing_subject",
  "variants": {
    "clean": {
      "overall": "fail",
      "critical": 1,
      "warnings": 0,
      "matched": 14,
      "mismatched": 0,
      "missing": 1,
      "extra": 0,
      "subjects_on_sheet": 14,
      "findings": [
        {
          "category": "mark",
          "field": "Physics",
          "result": "missing_upload",
          "severity": "critical",
          "entered_value": "76",
          "detail": "The subject entered on the application was not found on the mark sheet."
        }
      ]
    },
    "scanlike": {
      "overall": "fail",
      "critical": 1,
      "warnings": 0,
      "matched": 14,
      "mismatched": 0,
      "missing": 1,
      "extra": 0,
      "subjects_on_sheet": 14,
      "findings": [
        {
          "category": "mark",
          "field": "Physics",
          "result": "missing_upload",
          "severity": "critical",
          "entered_value": "76",
          "detail": "The subject entered on the application was not found on the mark sheet."
        }
      ]
    }
  }
}
```
