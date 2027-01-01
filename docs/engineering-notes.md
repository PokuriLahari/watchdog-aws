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





## First real AWS deployment (26 Dec 2026)

- Account type: "Sign up for AWS (new)" project account owned by a Builder ID, with no root user. Signed in using `aws login` (temporary credentials, no access keys created). The caller is a role named AccountFullAccessRole.

- The account's home Region is ap-southeast-2. The CLI offered it on login. Regional services outside the home Region are denied. We deployed to ap-southeast-2.

- First `sam deploy` failed at change-set creation with "AWS::EarlyValidation::PropertyValidation". The generic error did not name the cause. `aws cloudformation describe-events --change-set-name <name> --stack-name <stack>` showed it: "false is not a valid enum value. Supported values: [OFF, FLEXIBLE]" at FlexibleTimeWindow/Mode.

- Cause: unquoted `Mode: OFF` in template.yaml is parsed by YAML as boolean false. Fix: `Mode: "OFF"`. `sam validate --lint` had passed locally; only AWS's live validation caught it.

- Second deploy succeeded (stack watchdog-aws, ap-southeast-2).

- Test run 1 (manual invoke, site example.com): status baseline, no alert. Created 1 S3 object (156 bytes), DynamoDB items SITES/SITE#example, SITE#example/LATEST, and a HIST baseline item. Logs showed the JSON lines site_checked and run_summary, so the INFO logging fix works on real Lambda.

- Run 1 numbers: duration 1814.95 ms, billed 2504 ms, init (cold start) 688.27 ms, max memory 107 MB of 256 MB. site_checked duration 288.36 ms.

- Test run 2: site URL changed to a different page. Result: changed, major, notified true. The alert email arrived (SNS subscription was confirmed). Test run 3 straight after: unchanged, no second email.

- Observation: S3 keys contain colons and a plus sign from the ISO timestamp (works, but unusual).

- Kiro credits at this point: 39.03 of 50 used on the Free plan.

- Schedule was left DISABLED during testing.

## API deployed (1 Jan 2027)

- API Gateway REST API + API key + usage plan (2 req/s, burst 5, 500/day) deployed successfully on the new account type, region ap-southeast-2.
- Without key: 403. With key: 200. Unsafe URL (169.254.169.254): 400 "url is not allowed". Extra field: 400. Invalid JSON: 400. limit=0: 400. Create: 201 with random 16-hex id. Delete twice: 200 then 404.
- Review found and fixed 4 issues before deploy: validator error text leaked to client, deeply nested JSON gave 500, huge limit number gave 500, and limit check now happens before DNS lookup; duplicate URLs rejected.
- Known limitations: single shared key means every key holder sees and deletes all sites; the 20-site limit is not atomic; deleting a site leaves its history; history returns stored error text.
- The AWS login session expired after about 12 hours and had to be renewed with aws login.
- Tests: 199 passing.

