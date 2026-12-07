# Community release review

The initial export is limited to the navigation drivers and a new demo/test harness. The original production repository is not a dependency and its history is not copied.

Before changing visibility:

- Confirm the maintainer has redistribution rights for the imported code and approve the proposed license.
- Run the unit tests and review the CI result.
- Review the full community tree and commit metadata for personal information and credentials; run a dedicated secret scanner.
- Verify optional dependency versions, licenses and known vulnerabilities.
- Verify GPS behavior on actual hardware before claiming hardware validation.
- Keep production configuration, screenshots with real data, private endpoints, RF interference functionality, backup files and runtime state out of this repository.
- Publish only after the maintainer approves the release.

The community edition is intentionally not a complete copy of the private field tablet.
