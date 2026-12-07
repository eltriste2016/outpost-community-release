# Security and quality checks

## Check inventory

| Check | Scope |
| --- | --- |
| Navigation tests | Python 3.10, 3.12 and 3.14, without optional packages |
| GPS library integration | Python 3.12 with optional dependencies installed; real parser, synthetic input, no physical I2C |
| Python static checks | Compile source and tests; Ruff syntax and undefined-name checks |
| Python dependency audit | pip-audit resolves optional requirements and checks known vulnerability advisories |
| Secret scan | Gitleaks CLI, verified archive digest, redacted scan of fetched Git history |
| CodeQL Python | Security analysis with the security-extended query suite |
| Dependabot | Weekly proposed pip and GitHub Actions updates |

Actions are pinned to commit SHAs. Security tools use explicit versions; Python scanner versions are in separate CI requirements files. The optional runtime dependency ranges are unchanged; the audit resolves them rather than providing a reproducible runtime lockfile. Transitive CI tool dependencies are not fully locked. Review updates and audit results; a scan is not a guarantee of security.

## Maintainer setup after the first successful runs

1. In repository settings, enable private vulnerability reporting and Dependabot alerts where available. Review CodeQL alerts in the Security tab. If CodeQL default setup is already enabled, avoid conflicting configurations by choosing one setup.
2. Configure a branch ruleset for `main` requiring pull requests and the successful navigation, integration, static, dependency, secret and CodeQL checks. Select the actual check names from successful workflow runs. Do not require checks that have not run yet. Do not require a second reviewer if there is no independent maintainer available; document the limitation instead.
3. Keep workflow token permissions restricted. Do not use `pull_request_target` to run untrusted contributor code. Do not add production credentials to community workflows.
4. Review scheduled failures and Dependabot pull requests. Do not enable automatic merging of security updates without review and passing checks.
5. Run a local redacted secret scan before publishing changes and review author/committer email metadata. Automated secret scanning is not a complete personal-information review.

The workflows require network access on GitHub-hosted CI to install tools and retrieve advisory data. The offline demo and navigation runtime remain local. Physical receiver testing, dependency lockfile generation and a full security assessment are separate tasks.
