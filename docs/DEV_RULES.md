# Rules for any AI coding agent on this repo

- Work on ONE small task at a time. Stop and report when done.
- Never run: aws, sam deploy, sam delete, sam sync, git commit, git push. The owner runs these.
- Never read, print or write credentials, access keys or samconfig.toml.
- Never claim something works unless tests were run. Show the pytest result.
- Add or update tests for every change. All existing tests must still pass (151 now).
- Do not change files outside the task. List every file you changed.
- Do not weaken security checks (url_validator, fetcher). Do not add fake browser headers.
- Keep the honest User-Agent. Respect robots.txt once implemented.
- Quote YAML strings that look like booleans (OFF, ON, YES, NO) in template.yaml.
- Do not edit docs/engineering-notes.md. Report findings in your reply.
- Explain changes in plain, beginner-friendly language.
