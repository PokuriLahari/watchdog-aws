# Engineering notes

A running log of decisions, problems and measurements. Only record what actually happened.

## Environment (2026-12-15)

- Windows 11, Git 2.50.1, Python 3.12.10 (matches the Lambda runtime).
- AWS CLI 2.43.4 and SAM CLI 1.174.1 were already installed.
- IDE: Kiro 1.7.25, free plan.
- Dependencies: pytest 9.2.0, boto3 1.45.0.

## Decisions

### Separate repository
The original project (intelligent-website-change-detection) is untouched.
The AWS version lives in watchdog-aws so the original stays intact.

### `src/` layout
Application code goes in `src/watchdog/`, tests in `tests/`.
`pytest.ini` sets `pythonpath = src` so tests can import the package.

### Hand-written setup files
Foundation files were written by hand to save Kiro credits for the
detection engine and to make sure I understand every line.

## Bugs and challenges

(none yet)

## Cost observations

(none yet: no AWS resources deployed)