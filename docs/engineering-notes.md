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

### Detection rules (Phase 2)
- Kept the v1 classifier thresholds: major if more than 10% of old lines
  changed or more than 20 lines changed; minor if a keyword appears in
  changed lines or more than 3 lines changed.
- Keywords match whole words only (v1 used substring matching, so "new"
  matched "news").
- New status `trivial`: hash changed but too small to alert on. `none`
  means the hash is identical.
- Known limitation: the baseline snapshot is replaced even for trivial
  changes, so slow drift in small steps never alerts.

### Fetcher (Phase 2)
- Dropped v1's random sleep (Lambda bills for waiting) and browser
  impersonation. Uses an honest WatchDog user agent.
- Redirects are followed one hop at a time, with every target validated
  before it is requested (SSRF protection).

### Libraries
- requests and beautifulsoup4, packaged by SAM from requirements.
- Runtime and dev requirements will be split later so pytest is not
  shipped to Lambda.

## Bugs and challenges

- Design bug caught in review before implementation: the generated design
  split `get_text("\n")` output on newlines, which also split inside a single
  text node. A paragraph re-wrapped in the HTML source produced different
  output, violating the requirement that markup-whitespace-only differences
  compare equal, and the planned tests would not have caught it. Found by
  reviewing the design and testing a prototype. Fixed by iterating
  `soup.strings` and normalizing each text node; regression test added.

- Validator bug found by testing after implementation: `urlsplit` keeps a backslash inside the hostname while requests and urllib3 treat the backslash as ending the authority, so `http://127.0.0.1\.example.com/` validated as a public wildcard DNS name while the fetch would connect to 127.0.0.1. Fixed by requiring hostnames to be IP literals or IDNA labels of `[a-z0-9-]` (1 to 63 characters, no edge hyphens) and by rejecting `64:ff9b::/96` (NAT64).
  Status: fixed in b0fbc01 and verified by rerunning the attack cases
  (backslash hosts, NAT64, %00 and whitespace now rejected). Kiro estimate
  for the amendment: 4.08 credits. Known limitation: DNS can change between
  validation and connection (DNS rebinding); not mitigated

- Known limitation: the classifier's diff (difflib.SequenceMatcher with
  autojunk=False) took about 760 ms on 3,000 near-identical lines, while
  20,000 normal lines took about 54 ms. Pathological repetitive pages could
  be slow inside Lambda; a line cap is a possible later fix.

- Design bug in notification de-duplication: claims were keyed by
  (site, old_hash, new_hash) forever, so a page flipping A, B, A, B sent
  2 alerts for 4 real changes. All 109 tests passed anyway. Found with a
  flip-flop probe. Fix: key claims on the previous snapshot's fetched_at
  as well, so retries still de-duplicate but repeat changes alert.
  Known gap kept: a crash between claiming and sending loses that alert.

## Cost observations

- Kiro spec 1 (normalizer and hasher): requirements phase 0.88 credits;
  whole session (requirements, design, tasks, implementation) 5.05 credits.
- AWS: no resources deployed yet.



