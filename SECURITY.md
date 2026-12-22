# Security Policy

## Supported versions

Security fixes target the latest published release on [GitHub Releases](https://github.com/cynkai/git-whatelse/releases). Older tags are not maintained.

## Reporting a vulnerability

Please do not report security issues in a public issue with exploit details, private repository contents, or tokens.

Check [Security advisories](https://github.com/cynkai/git-whatelse/security/advisories) first. If **Report a vulnerability** is available, use it to submit a private report.

Private reporting was disabled on 2026-12-23. If the button is missing and you are comfortable making a **public contact request**, use [Request a private contact](https://github.com/cynkai/git-whatelse/issues/new?template=security_contact.yml). Keep the default title and check only the contact box. Your username and request will be visible. Wait for a maintainer to provide a private channel. Never put report details in the issue or comments.

Please include, once a private channel is available:

- The affected version, install method, and operating system.
- The affected surface: CLI, pre-commit hook, GitHub Action, or browser demo.
- A minimal reproduction or description of the impact.
- Whether the issue requires untrusted repository contents, untrusted pull request input, or local user action.

## Scope notes

- The CLI reads local Git metadata and does not require network access or API keys for local reviews.
- The GitHub Action runs in the workflow runner. Its optional PR comment feature uses the workflow token and the permissions granted by the workflow.
- The browser demo is static and does not send repository names or PR numbers to GitHub until the user clicks the lookup button, as described in the README.
- Do not include real secrets, private repository names, or tokens in public issues, pull requests, or benchmark fixtures.

## Disclosure

Maintainers will acknowledge a report through the private channel, investigate, and coordinate a fix and disclosure with the reporter. This is a volunteer project, so response times may vary.
