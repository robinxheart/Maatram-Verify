# 06 · Income certificate above the limit

> All names, institutions, numbers and documents in this folder are fictional. The images are synthetic drawings and are not valid identity or education records.

## What this scenario demonstrates

The income certificate records INR 320,000, above the INR 250,000 limit. Marks, identity and the portrait are otherwise clean.

## Entered application values

- **Applicant:** Lakshmi Narayanan
- **Date of birth:** 2008-04-26
- **Father's name:** Narayanan Krishnan
- **Mother's name:** Gomathi Krishnan
- **Phone:** +91 90000 00006
- **Address:** 9, Riverbank Road, Thanjavur 613001
- **Orphan:** No
- **First graduate:** No

The complete field-by-field form order is in [`form_values.txt`](form_values.txt).

## Uploaded documents

| File | Printed values |
| --- | --- |
| profile.jpg | Drawn illustration; 480 × 600 px; sample band at the foot. |
| income.jpg | Certificate INC/2026/0911; annual income INR 3,20,000; issue date 10/09/2026. |
| marksheet_10.jpg | Name Lakshmi Narayanan; register KSB2024A7006; session 2024; Mathematics 85, Science 83, Social Science 80, English 84, Tamil 81. |
| marksheet_11.jpg | Name Lakshmi Narayanan; register NHS2025A8006; session 2025; Mathematics 82, English 84, Physics 79, Chemistry 77, Computer Science 83. |
| marksheet_12.jpg | Name Lakshmi Narayanan; register NHS2026A9006; session 2026; Mathematics 87, English 85, Physics 83, Chemistry 81, Computer Science 84. |

Each file above is present in both `clean/` and `scanlike/`. The scan-like variant has a 1–2° tilt, mild blur, light grain and uneven lighting; it is not a different document.

## Expected pipeline outcome

**Overall: fail.** 1 critical finding(s) and 0 warning(s) are expected.

| Category | Field | Result | Severity | Entered | Uploaded | Detail |
| --- | --- | --- | --- | --- | --- | --- |
| document | Annual income | fail | critical | — | INR 320,000 | The certificate records INR 320,000 annual income, above the INR 250,000 limit. |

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

- The certificate is current; the amount is the only critical finding.

## Machine-readable expectation

The verifier reads the JSON block below and compares it with the real validation run. `findings` lists every finding whose severity is `critical` or `warning`; informational findings are not listed.

```json expected-result
{
  "scenario": "06_income_above_limit",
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
          "field": "Annual income",
          "result": "fail",
          "severity": "critical",
          "uploaded_value": "INR 320,000",
          "required_value": "at most INR 250,000",
          "difference": 70000.0,
          "detail": "The certificate records INR 320,000 annual income, above the INR 250,000 limit."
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
          "field": "Annual income",
          "result": "fail",
          "severity": "critical",
          "uploaded_value": "INR 320,000",
          "required_value": "at most INR 250,000",
          "difference": 70000.0,
          "detail": "The certificate records INR 320,000 annual income, above the INR 250,000 limit."
        }
      ]
    }
  }
}
```
