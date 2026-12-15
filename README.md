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
| 2 | Core detection