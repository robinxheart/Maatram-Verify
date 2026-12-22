# 10 · Class 11 and Class 12 names disagree

> All names, institutions, numbers and documents in this folder are fictional. The images are synthetic drawings and are not valid identity or education records.

## What this scenario demonstrates

The Class 11 sheet prints Aditya Raghavan while the application and Class 12 sheet print Aditya Rajagopal. The Class 11 identity check must fail critically; the rest of the application is clean.

## Entered application values

- **Applicant:** Aditya Rajagopal
- **Date of birth:** 2008-03-19
- **Father's name:** Rajagopal Menon
- **Mother's name:** Deepa Menon
- **Phone:** +91 90000 00010
- **Address:** 27, Station Road, Kumbakonam 612001
- **Orphan:** No
- **First graduate:** No

The complete field-by-field form order is in [`form_values.txt`](form_values.txt).

## Uploaded documents

| File | Printed values |
| --- | --- |
| profile.jpg | Drawn illustration; 480 × 600 px; sample band at the foot. |
| marksheet_10.jpg | Name Aditya Rajagopal; register KSB2024A7010; session 2024; Mathematics 87, Science 85, Social Science 82, English 86, Tamil 83. |
| marksheet_11.jpg | Name Aditya Raghavan; register NHS2025A8010; session 2025; Mathematics 83, English 86, Physics 81, Chemistry 79, Computer Science 85. |
| marksheet_12.jpg | Name Aditya Rajagopal; register NHS2026A9010; session 2026; Mathematics 88, English 85, Physics 83, Chemistry 81, Computer Science 86. |

Each file above is present in both `clean/` and `scanlike/`. The scan-like variant has a 1–2° tilt, mild blur, light grain and uneven lighting; it is not a different document.

## Expected pipeline outcome

**Overall: fail.** 1 critical finding(s) and 0 warning(s) are expected.

| Category | Field | Result | Severity | Entered | Uploaded | Detail |
| --- | --- | --- | --- | --- | --- | --- |
| identity | Applicant name | mismatch | critical | Aditya Rajagopal | Aditya Raghavan | The name printed on the mark sheet does not match the application. |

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

- Class 10 and Class 12 print the correct name.
- Only the Class 11 name differs.

## Machine-readable expectation

The verifier reads the JSON block below and compares it with the real validation run. `findings` lists every finding whose severity is `critical` or `warning`; informational findings are not listed.

```json expected-result
{
  "scenario": "10_class11_class12_name_conflict",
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
          "entered_value": "Aditya Rajagopal",
          "uploaded_value": "Aditya Raghavan",
          "measured_value": "71% similarity",
          "required_value": "at least 86%",
          "detail": "The name printed on the mark sheet does not match the application."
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
          "entered_value": "Aditya Rajagopal",
          "uploaded_value": "Aditya Raghavan",
          "measured_value": "71% similarity",
          "required_value": "at least 86%",
          "detail": "The name printed on the mark sheet does not match the application."
        }
      ]
    }
  }
}
```
