# WatchDog AWS

Serverless website change detection on AWS.

Python · AWS Lambda · EventBridge · DynamoDB · S3 · SNS · AWS SAM

## What this project is

WatchDog AWS monitors websites, detects meaningful content changes using
SHA-256 hashing, stores historical snapshots, and notifies users when a
monitored page changes.

It is a cloud-native redesign of my earlier local application,
[intelligent-website-change-detection](https://github.com/PokuriLahari/intelligent-website-change-detection),
which used Flask, SQLite-style local storage and SMTP email.

## Planned architecture

| Service | Role |
|---|---|
| EventBridge Scheduler | Triggers scheduled checks |
| Lambda | Fetches, normalizes and hashes page content |
| S3 | Stores page snapshots |
| DynamoDB | Stores website configuration and change history |
| SNS | Sends email notifications |
| API Gateway | API for managing websites and reading results |
| CloudWatch | Logs and monitoring |
| AWS SAM | Infrastructure as code |
| Amazon Bedrock (optional) | Summarizes detected changes |

SHA-256 hashing is the deterministic change detector. Bedrock, if added,
only explains changes. It never decides whether a change happened.

## Status

This project is under active development. Nothing is deployed to AWS yet.

| Phase | Description | State |
|---|---|---|
| 1 | Project foundation | Done |
| 2 | Core detection engine | Not started |
| 3 | AWS storage (S3, DynamoDB) | Not started |
| 4 | Serverless automation | Not started |
| 5 | Notifications | Not started |
| 6 | AI summaries (Bedrock) | Not started |
| 7 | API and dashboard | Not started |
| 8 | Deployment and validation | Not started |

## Local setup (Windows PowerShell)

Requires Python 3.12 (the Lambda runtime version).

```powershell
git clone https://github.com/PokuriLahari/watchdog-aws
cd watchdog-aws
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
pytest -v
```

## Project layout

```
src/watchdog/   application code
tests/          pytest tests
docs/           engineering notes
```

## Security

No credentials are stored in this repository. AWS access will use IAM
roles and environment-based configuration.

## Notes

Engineering decisions, bugs and cost observations are logged in
[docs/engineering-notes.md](docs/engineering-notes.md).