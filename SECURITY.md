# Security Policy

OUTPOST Community Edition is an experimental navigation preview, not a certified navigation or emergency system. Security fixes target the current main branch. There is no guaranteed response time or supported legacy release policy.

## Reporting a vulnerability

Use the repository Security tab and **Report a vulnerability** when private vulnerability reporting is enabled. If that option is unavailable, open a public issue asking the maintainer to enable a private reporting channel, without describing the vulnerability or including sensitive evidence.

A private report should include the affected commit, reproduction steps using synthetic data, expected and actual behavior, and potential impact. Do not test against systems without permission. Never post credentials, personal location data, private infrastructure details or exploit details in public issues, pull requests or workflow logs.

## Security checks

The repository includes Python static checks, dependency auditing, redacted Git history secret scanning, CodeQL analysis and weekly Dependabot update configuration. These checks are designed to run in GitHub Actions and do not add a network dependency to the offline runtime. A clean scan does not prove the absence of vulnerabilities.

Review failures and security alerts before merging. Do not bypass a failed check without documenting the reason and risk. If a real secret is exposed, revoke or rotate it immediately; deleting it from the latest commit is insufficient.

## Location privacy and safety

Keep real tracks and GPX exports private. Use synthetic data in tests and examples. The optional GPS command prints live locations to local output; do not upload that output without reviewing it. Hardware behavior remains subject to physical validation. Never rely on OUTPOST as your sole emergency, navigation or communication system.
