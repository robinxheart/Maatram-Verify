# 03 · Profile photo below the minimum size

> All names, institutions, numbers and documents in this folder are fictional. The images are synthetic drawings and are not valid identity or education records.

## What this scenario demonstrates

Every mark and identity field matches, but the photograph is only 260 × 340 px. The photo rule must fail on resolution while the rest of the application remains clean.

## Entered application values

- **Applicant:** Karthik Venkatesan
- **Date of birth:** 2007-12-21
- **Father's name:** Venkatesan Ravi
- **Mother's name:** Nirmala Ravi
- **Phone:** +91 90000 00003
- **Address:** 18, Temple Road, Madurai 625001
- **Orphan:** No
- **First graduate:** No

The complete field-by-field form order is in [`form_values.txt`](form_values.txt).

## Uploaded documents

| File | Printed values |
| --- | --- |
| profile.jpg | Drawn illustration; 260 × 340 px; sample band at the foot. |
| marksheet_10.jpg | Name Karthik Venkatesan; register KSB2023A7003; session 2023; Mathematics 76, Science 74, Social Science 71, English 78, Tamil 73. |
| marksheet_11.jpg | Name Karthik Venkatesan; register NHS2024A8003; session 2024; Mathematics 72, English 75, Physics 70, Chemistry 69, Computer Science 77. |
| marksheet_12.jpg | Name Karthik Venkatesan; register NHS2025A9003; session 2025; Mathematics 80, English 78, Physics 76, Chemistry 74, Computer Science 79. |

Each file above is present in both `clean/` and `scanlike/`. The scan-like variant has a 1–2° tilt, mild blur, light grain and uneven lighting; it is not a different document.

## Expected pipeline outcome

**Overall: fail.** 1 critical finding(s) and 0 warning(s) are expected.

| Category | Field | Result | Severity | Entered | Uploaded | Detail |
| --- | --- | --- | --- | --- | --- | --- |
| photo | Resolution | fail | critical | — | profile.jpg | The scan is 260 × 340 px. Use at least 300 × 400 px so the face can be checked. |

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

- The photo is a drawn illustration, not a real person.
- Resolution 260 × 340 px is below the 300 × 400 px minimum.

## Machine-readable expectation

The verifier reads the JSON block below and compares it with the real validation run. `findings` lists every finding whose severity is `critical` or `warning`; informational findings are not listed.

```json expected-result
{
  "scenario": "03_bad_photo",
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
          "category": "photo",
          "field": "Resolution",
          "result": "fail",
          "severity": "critical",
          "uploaded_value": "profile.jpg",
          "measured_value": "260 × 340 px",
          "required_value": "300–6000 × 400–8000 px",
          "detail": "The scan is 260 × 340 px. Use at least 300 × 400 px so the face can be checked."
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
          "category": "photo",
          "field": "Resolution",
          "result": "fail",
          "severity": "critical",
          "uploaded_value": "profile.jpg",
          "measured_value": "260 × 340 px",
          "required_value": "300–6000 × 400–8000 px",
          "detail": "The scan is 260 × 340 px. Use at least 300 × 400 px so the face can be checked."
        }
      ]
    }
  }
}
```
