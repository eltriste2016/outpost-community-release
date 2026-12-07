# Contributing to OUTPOST

Contributions are welcome.

1. Create a branch for your proposed changes.
2. Include tests for new functionality.
3. Run the navigation test suite.
4. Document hardware requirements and limitations.
5. Submit a pull request for review.

Do not include credentials, personal location data,
private infrastructure details or unauthorized code.

Contributors must have permission to submit their code
under the project license.

## Automated quality checks

Run the tests and synthetic demo before submitting a change:

```sh
python3 -m unittest discover -s tests -v
python3 fieldtablet.py demo
```

For GPS parser integration tests, install `requirements.txt` in an isolated virtual environment and repeat the suite. Without the optional parser, these tests are skipped. The integration tests do not open a physical receiver.

Review the GitHub Actions results and any security alerts before merging. See `docs/SECURITY_CHECKS.md` for the check inventory and maintainer setup. Do not publish real tracks, private logs or unredacted security findings.
