# Maatram Verify upgrade: standing rules

- Work on branch feature/portal-upgrade. Extend the existing code; never rebuild or remove existing features or data. Keep existing tests passing, updating only those that Phase 1 privacy changes supersede.
- Deterministic rules only for validation, authenticity, eligibility, auto-decisions and recommendations. No LLM there.
- Auto-reject only on verified clear failures: total below 80%, or a missing mandatory subject with official_confirmed=true. Uncertain cases go to PENDING ADMIN REVIEW. Authenticity scores never auto-reject.
- Synthetic data only. Documents encrypted at rest. Aadhaar masked to last 4 digits everywhere (UI, API, logs, PDFs, notifications, chatbot). Never log sensitive values or document contents.
- Additive migrations only; back up SQLite first. Keep Render/Vercel compatibility; no torch or tensorflow. New env vars go in .env.example and DEPLOY.md with safe defaults.
- Rules and thresholds live in config/settings (rules.yaml), not in code.
- Do not restyle existing pages until Phase 7. Reuse existing styles.
- Work in small sub-steps. Do NOT re-audit the whole repository. Read only the files a sub-step touches. Write code early, run the relevant tests, then move on.
- Where something is unspecified, use the [DEFAULT] from the plan and list it in the report. Do not ask questions that are not blocking.
- Report format after each sub-step: what was built, files changed, tests (count), manual checks, limitations.