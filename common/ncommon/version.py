"""Einzige Quelle der Versionsnummer für Server und Agent."""
APP_VERSION = "v2.0.0-dev"
GITHUB_REPO = "maxxxxter/NightmareCatcher"


def version_tuple(tag: str) -> tuple:
    """'v1.10.0' -> (1, 10, 0); Vorabversionen ('v2.0.0-dev') zählen wie ihre Basis."""
    try:
        core = str(tag).lstrip("v").split("-", 1)[0]
        return tuple(int(x) for x in core.split("."))
    except (ValueError, AttributeError):
        return (0,)
