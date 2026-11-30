---
name: pytest-review
description: Review pytest tests, fixtures, mocks, async tests and test coverage without executing repository code.
---
# pytest review

- Check tests for changed behaviour, validation, authorization, errors and boundary cases.
- Check fixtures for shared mutable state, cleanup and leaked resources.
- Check mocks do not bypass behaviour or hide integration failures.
- Check async tests use appropriate async fixtures and clients.
- Check parametrization and assertions are meaningful.
- Identify flaky tests, order dependencies and external-service dependencies.
- Do not execute tests or import repository conftest.py in this review MVP.
- Do not claim tests passed. Suggest missing tests with concrete scenarios.
