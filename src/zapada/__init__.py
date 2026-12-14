"""Zapada Studio. Importing the package prepares an installed app (zapada.runtime.bundle) before anything loads a
native library."""
from zapada.runtime import bundle as _bundle

_bundle.activate()
