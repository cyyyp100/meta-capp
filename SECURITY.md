# Security Policy

## Threat model in one paragraph

Meta-Capp is a **local-first desktop application**. The FastAPI backend binds to
`127.0.0.1:8756` and is embedded in the desktop shell; every API call and WebSocket must
carry a per-launch token (in a header or the URL, never in a cookie, which every port of
127.0.0.1 shares), and requests from another origin or another local site are refused.
The native window only ever shows the app. The app talks to a local Ollama instance on
`127.0.0.1:11434`. There is no
account, no telemetry, no remote API. All learner data — documents, sessions, answers,
gauges, flashcards — lives in a local SQLite database (`data/nwol.db` in development,
the OS application-data directory when packaged).

**One outbound request exists, opt-in and off by default**: the update check
(`nwol/services/updates.py`) reads the latest version number from GitHub's API when the
user asks for it. Its response is treated as untrusted input: only a strictly validated
version number is kept, the download URL is hard-coded, redirects are not followed and
TLS is always verified.

That shapes what counts as a vulnerability here: anything that makes the app process
untrusted input unsafely (a malicious PDF or source file, a restored backup, a hostile
update response), exposes the local server or database beyond the machine, lets a web
page reach the local API or the native bridge, leaks data off the device, or lets an
imported document influence execution.

**Other accounts on the same computer are in scope.** A family computer or a school
machine often has several accounts, and they all share `127.0.0.1`. Another account must
not reach a learner's data or session through the local server, take over the app's
window by holding its port first, or read what the app sends to Ollama. A second launch
reopens a running instance only once it proves it knows that instance's token; on Linux,
the server refuses connections that the kernel shows as opened by another account, and the
app sends nothing to an Ollama that the kernel shows as run by another account. **Known limit:** on macOS and Windows, an Ollama
started by another account and holding `127.0.0.1:11434` is not detected — the app would
use it, as it uses an Ollama shared between the accounts of a family Mac.

## Supported versions

Security fixes land on `main` and ship in the next release. Only the latest release is
supported.

| Version | Supported |
|---|:--:|
| Latest release | ✅ |
| Older releases | ❌ |

## Reporting a vulnerability

**Please do not open a public issue for a security problem.**

Report it privately through **GitHub Security Advisories**: the *Security* tab →
*Report a vulnerability*. The report stays visible only to you and the maintainers until
a fix ships.

Please include:

- what the issue is and why it matters,
- the affected version, OS and Python version,
- reproduction steps, ideally with a minimal sample (a PDF, a request, a payload),
- the impact you believe it has, and any suggested fix.

## What to expect

| Stage | Target |
|---|---|
| Acknowledgement of your report | within **72 hours** |
| Initial assessment and severity | within **7 days** |
| Fix or mitigation plan communicated | within **30 days** |

This is a small, largely single-maintainer project — those are honest targets, not a
contractual SLA. You will be kept informed if something takes longer.

Please give a reasonable window for a fix before public disclosure. Reporters are
credited in the release notes unless they prefer to stay anonymous.

## Out of scope

- Vulnerabilities that require code already running as the learner's own account (it
  can read the database directly), administrator or root access, or physical access to
  the machine. Another, ordinary account on the same computer is **in scope** (see
  above).
- The local SQLite database being readable by the user who owns it — this is by design.
- Findings from automated scanners with no demonstrated impact.
- Issues in Ollama, the models it serves, or other upstream dependencies; report those
  upstream (tell us too if Meta-Capp makes the impact worse).
- Model output quality: hallucinations, bad pedagogy or wrong answers are bugs, not
  vulnerabilities — open a normal issue.

## Automated checks

CI runs `pip-audit`, `npm audit`, secret scanning (gitleaks) and a dependency licence
check (`scripts/third_party_notices.py --check`) on every push and pull request, and the
release pipeline re-runs them as a blocking gate before publishing a binary. Each release
publishes `SHA256SUMS.txt` next to the archives; signed builds can also be checked with
`codesign --verify` (macOS) or the file's *Digital Signatures* tab (Windows).
