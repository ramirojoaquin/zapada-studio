# Security policy

## Reporting a vulnerability

If you find a security problem in Zapada Studio, report it privately, not in a public issue, through one of these:

- **The app's form.** Open the command palette (`Ctrl+K`), choose "Report a problem...", start the description with
  "Security" and leave an email address if you want an answer. The report goes only to the project and comes back with
  a report number.
- **Email** to contact@zapada.studio, with "Security" in the subject.

Please include what you found, the version of Zapada Studio and your operating system, and the steps to reproduce it.
Do not include audio, works or personal data that the report does not need.

Zapada Studio is a personal project offered without warranty (see the "License" section of the [README](README.md)):
reports are read and handled when possible, and no response or fix time is promised. Once a fix is released, the report
can be credited in the [CHANGELOG](CHANGELOG.md) if you want.

## Supported versions

Only the latest release receives fixes. The installed app checks for new releases once a day and, by default, downloads
the signed installer and applies it when the app quits (it can instead only notify, or do nothing, in Settings); the
check is turned off for good with the `ZAPADA_NO_UPDATE_CHECK` environment variable.

## Scope

What runs on your computer: the app, its command line, the installers and the steps it runs in the background. The app
contacts the network only for what you ask (downloads from a URL, searches, lyrics from LRCLIB, problem reports), the
daily release check and the first download of the AI engine and its models, all verified by sha256. The websites and
services the app downloads from are not part of the project.
