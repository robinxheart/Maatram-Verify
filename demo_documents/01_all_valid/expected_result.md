# 01 · All documents valid

> All names, institutions, numbers and documents in this folder are fictional. The images are synthetic drawings and are not valid identity or education records.

## What this scenario demonstrates

Every entered mark, identity field, supporting certificate and photo check agrees. The application should pass without a review.

## Entered application values

- **Applicant:** Aarav Natarajan
- **Date of birth:** 2008-06-14
- **Father's name:** Arun Natarajan
- **Mother's name:** Kalaiselvi Natarajan
- **Phone:** +91 90000 00001
- **Address:** 22, Aravind Nagar, Adyar, Chennai 600041
- **Orphan:** No
- **First graduate:** Yes

The complete field-by-field form order is in [`form_values.txt`](form_values.txt).

## Uploaded documents

| File | Printed values |
| --- | --- |
| profile.jpg | Drawn illustration; 480 × 600 px; sample band at the foot. |
| aadhaar.jpg | Name Aarav Natarajan; DOB 2008-06-14; number 1059 6296 3516; QR carries the same number. |
| income.jpg | Certificate INC/2026/0910; annual income INR 2,10,000; issue date 10/09/2026. |
| community.jpg | Certificate COM/2026/1012; name Aarav Natarajan; community BC; issue date 12/10/2026. |
| first_graduate.jpg | Certificate FG/2026/1102; first graduate YES; issue date 02/11/2026. |
| marksheet_10.jpg | Name Aarav Natarajan; register KSB2023A7001; session 2023; Mathematics 94, Science 91, Social Science 88, English 90, Tamil 86. |
| marksheet_11.jpg | Name Aarav Natarajan; register NHS2024A8001; session 2024; Mathematics 88, English 90, Physics 85, Chemistry 84, Computer Science 92. |
| marksheet_12.jpg | Name Aarav Natarajan; register NHS2025A9001; session 2025; Mathematics 92, English 88, Physics 90, Chemistry 86, Computer Science 89. |

Each file above is present in both `clean/` and `scanlike/`. The scan-like variant has a 1–2° tilt, mild blur, light grain and uneven lighting; it is not a different document.

## Expected pipeline outcome

**Pass.** Every subject mark matches, the identity fields are consistent, the photograph satisfies every photo rule, and the supporting documents are current and within their limits. No review item is created.

### Summary

| Measure | clean | scanlike |
| --- | --- | --- |
| Overall | pass | pass |
| Critical findings | 0 | 0 |
| Warnings | 0 | 0 |
| Matched subject marks | 15 | 15 |
| Mismatched marks | 0 | 0 |
| Missing subjects | 0 | 0 |
| Subjects on sheet | 15 | 15 |

## Notes for the presenter

- This is the only scenario intended to reach `pass`.
- The Aadhaar QR carries the printed number, so the QR check matches.
- Certificate dates are fixed in 2026; re-generate if the 12-month income window has moved.

## Machine-readable expectation

The verifier reads the JSON block below and compares it with the real validation run. `findings` lists every finding whose severity is `critical` or `warning`; informational findings are not listed.

```json expected-result
{
  "scenario": "01_all_valid",
  "variants": {
    "clean": {
      "overall": "pass",
      "critical": 0,
      "warnings": 0,
      "matched": 15,
      "mismatched": 0,
      "missing": 0,
      "extra": 0,
      "subjects_on_sheet": 15,
      "findings": []
    },
    "scanlike": {
      "overall": "pass",
      "critical": 0,
      "warnings": 0,
      "matched": 15,
      "mismatched": 0,
      "missing": 0,
      "extra": 0,
      "subjects_on_sheet": 15,
      "findings": []
    }
  }
}
```
