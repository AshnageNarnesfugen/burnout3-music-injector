"""Single source of truth for the application version.

Every user-visible version string (window title, header, footer, the GUIDE tab) reads
__version__ from here — nothing hardcodes a number — so the UI can't drift out of sync
with the release again. The release workflow (.github/workflows/manual.yml) also stamps
this value from the git tag before PyInstaller runs, so a published binary always shows
the version of the release it came from even if this file wasn't bumped by hand.

Bump it in the same commit as the feature, then tag the release with the same number.
"""

# v15.0 = 220-track ceiling + 3-digit list numbers; v15.1 = NTSC play-loc persistence;
# v16.0 = play-loc persistence on both PAL discs too (full three-disc parity);
# v16.1 = the first menu open after a reboot now shows the restored settings.
__version__ = "16.1"

APP_NAME = "Burnout 3: Takedown — Custom Music Injector"
