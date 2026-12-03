# Security policy

## Supported versions

Pith is early software. Only the latest `main` is supported: fixes land there and are not backported.

## Reporting a vulnerability

Please report privately, not in a public issue or pull request. On the repository's **Security** tab choose
**Report a vulnerability**, or open
<https://github.com/shaaanya/pith/security/advisories/new>. This creates a private advisory that only you and
the maintainers can see.

Include the commit you tested, the steps to reproduce, and what an attacker gains. Use made-up data: do not
attach your Pith home, tokens or saved content.

## In scope

Pith fetches URLs, reads untrusted files and can hand text to a host agent, so these matter most:

- **SSRF:** a link from imported content, or a redirect from a public site, reaching a loopback or private address.
- **Path traversal:** a file name, archive or backup writing or reading outside the Pith home.
- **Token handling:** bypassing, leaking or guessing the dashboard or HTTP ingest token, or a non-loopback
  listener running without one.
- **Prompt injection reaching a host agent:** saved content escaping its delimiters or passing output validation
  so that it makes the agent act on it.

The protections Pith has today, and their limits, are listed under
[Security notes](docs/limitations.md#security-notes). A hostile page swaying the wording of a note is a known
limit; a way to turn that into an action or a data leak is in scope.
