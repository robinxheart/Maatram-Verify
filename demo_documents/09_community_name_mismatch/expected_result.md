# 09 · Community certificate carries another name

> All names, institutions, numbers and documents in this folder are fictional. The images are synthetic drawings and are not valid identity or education records.

## What this scenario demonstrates

The community certificate is otherwise well formed, but it prints Harini Raghunathan instead of the applicant Harini Krishnamurthy. The name comparison must fail critically.

## Entered application values

- **Applicant:** Harini Krishnamurthy
- **Date of birth:** 2008-05-08
- **Father's name:** Krishnamurthy Rao
- **Mother's name:** Shobha Rao
- **Phone:** +91 90000 00009
- **Address:** 3, College Road, Tirunelveli 627001
- **Orphan:** No
- **First graduate:** No

The complete field-by-field form order is in [`form_values.txt`](form_values.txt).

## Uploaded documents

| File | Printed values |
| --- | --- |
| profile.jpg | Drawn illustration; 480 × 600 px; sample band at the foot. |
| community.jpg | Certificate COM/2026/1013; name Harini Raghunathan; community BC; issue date 12/10/2026. |
| marksheet_10.jpg | Name Harini Krishnamurthy; register KSB2024A7009; session 2024; Mathematics 81, Science 79, Social Science 76, English 80, Tamil 78. |
| marksheet_11.jpg | Name Harini Krishnamurthy; register NHS2025A8009; session 2025; Mathematics 77, English 80, Physics 75, Chemistry 73, Computer Science 79. |
| marksheet_12.jpg | Name Harini Krishnamurthy; register NHS2026A9009; session 2026; Mathematics 84, English 82, Physics 80, Chemistry 78, Computer Science 83. |

Each file above is present in both `clean/` and `scanlike/`. The scan-like variant has a 1–2° tilt, mild blur, light grain and uneven lighting; it is not a different document.

## Expected pipeline outcome

**Overall: fail.** 1 critical finding(s) and 0 warning(s) are expected.

| Category | Field | Result | Severity | Entered | Uploaded | Detail |
| --- | --- | --- | --- | --- | --- | --- |
| identity | Applicant name | mismatch | critical | Harini Krishnamurthy | Harini Raghunathan | The name printed on this document does not match the application. |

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

- The certificate father's name and address match the application.
- Only the applicant name is different.

## Machine-readable expectation

The verifier reads the JSON block below and compares it with the real validation run. `findings` lists every finding whose severity is `critical` or `warning`; informational findings are not listed.

```json expected-result
{
  "scenario": "09_community_name_mismatch",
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
          "category": "identity",
          "field": "Applicant name",
          "result": "mismatch",
          "severity": "critical",
          "entered_value": "Harini Krishnamurthy",
          "uploaded_value": "Harini Raghunathan",
          "measured_value": "68% similarity",
          "required_value": "at least 86%",
          "detail": "The name printed on this document does not match the application."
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
          "category": "identity",
          "field": "Applicant name",
          "result": "mismatch",
          "severity": "critical",
          "entered_value": "Harini Krishnamurthy",
          "uploaded_value": "Harini Raghunathan",
          "measured_value": "68% similarity",
          "required_value": "at least 86%",
          "detail": "The name printed on this document does not match the application."
        }
      ]
    }
  }
}
```
