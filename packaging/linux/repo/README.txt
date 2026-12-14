Zapada Studio for Linux (x86_64): APT and DNF repository

The signed metadata lives here (https://zapada.studio/linux/); the packages themselves are downloaded from the GitHub
Releases of https://github.com/ramirojoaquin/zapada-studio.

Debian, Ubuntu and derivatives:

  sudo curl -fsSL https://zapada.studio/linux/zapada-archive-keyring.gpg -o /usr/share/keyrings/zapada-archive-keyring.gpg
  sudo curl -fsSL https://zapada.studio/linux/zapada.sources -o /etc/apt/sources.list.d/zapada.sources
  sudo apt update && sudo apt install zapada-studio

  Or, in one step, install the small package that carries the key and the source:
  curl -fsSLO https://zapada.studio/linux/zapada-archive-keyring.deb && sudo apt install ./zapada-archive-keyring.deb

Fedora, RHEL and derivatives:

  sudo curl -fsSL https://zapada.studio/linux/zapada.repo -o /etc/yum.repos.d/zapada.repo
  sudo dnf install zapada-studio

Updates then come with the system's own updater (apt upgrade, dnf upgrade).

Signing key fingerprint: see zapada-archive-keyring.asc (gpg --show-keys zapada-archive-keyring.asc).
