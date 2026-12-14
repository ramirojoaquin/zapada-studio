# Code signing policy

Free code signing provided by [SignPath.io](https://signpath.io), certificate by [SignPath Foundation](https://signpath.org).

This policy applies to the Windows installer of Zapada Studio, an open source project under the GPL-3.0-or-later
license. Signing is not active yet: this document is the policy the project follows when it is.

## What is signed

Only the Windows installer, `Zapada-Studio-<version>-x64.msi`, and the files it contains that are built by this
project (the `Zapada Studio.exe` launcher). Nothing else is signed: the third-party programs and libraries inside the
installer keep the signature, or the lack of it, they came with.

## Who builds

The installer is built from the public repository, https://github.com/ramirojoaquin/zapada-studio, by GitHub Actions
(`.github/workflows/release.yml`) on a GitHub-hosted Windows runner, when a version tag is pushed. The build runs from
the source of that tag with no manual step. The signing request is sent from that same workflow, so only an artifact
built from the repository can be signed.

## Roles

- Author and committer: the maintainer and the contributors whose pull requests the maintainer merges.
- Reviewer: Ramiro Gómez, maintainer of the project. Every change reaches the main branch through his review.
- Approver: Ramiro Gómez. He approves each signing request, which happens only for a tagged release he made.

All members with signing roles use multi-factor authentication on GitHub and on SignPath.

## Rules

- Only releases of this project are signed, never software from other projects or from other sources.
- Nothing is signed that was not built by the release workflow from the repository.
- The project does not ship malware or potentially unwanted programs: no hidden functions, no adware, no collection of
  data beyond what is written under "Privacy".
- A signing request is approved only after the maintainer checked that the tag, the version in `pyproject.toml` and
  the entry of `CHANGELOG.md` agree (`scripts/check-release-version.py` enforces it in the workflow).
- If a signed release turns out to be defective or compromised, the certificate use is reported to SignPath
  Foundation, the release is withdrawn and the vulnerability process of [SECURITY.md](SECURITY.md) applies.

## Privacy

Zapada Studio runs on your computer. Your works, files, songs and settings are never uploaded. The program makes only
these two kinds of connection to the project, apart from the downloads you ask for (models, add-ons, videos):

1. **Daily check for a new version** (`src/zapada/runtime/updates.py`). When the app starts and then once a day, it
   requests the public file `latest.json` of the latest GitHub release, with the fixed user agent
   `zapada-studio-update-check`. The request carries no identifier, no version, no system information and nothing
   about your works; as with any web request, GitHub sees the IP address it comes from. It can be turned off in
   Settings, and for good with the `ZAPADA_NO_UPDATE_CHECK` environment variable.
2. **Anonymous problem report, only when you send one** (`src/zapada/problem_report.py`). Nothing is sent unless you
   open "Report a problem" and press send. It then asks the project's report receiver (`https://zapada.studio/api`)
   for a captcha challenge and posts: the description you wrote; your email, only if you typed one; the app version;
   and, if you leave the box checked, the diagnostics, which the window shows in full before sending: operating
   system name, release, version and architecture, the Python and PySide6 versions, the graphics card and driver, the
   PyTorch build and which engines are installed. The user name and the home folder are replaced by placeholders. No
   works, file names, environment variables, tokens or logs are sent.

The program has no telemetry, no analytics and no automatic crash reports.

## Contact

Questions about this policy: see [SECURITY.md](SECURITY.md) and write to contact@zapada.studio.
