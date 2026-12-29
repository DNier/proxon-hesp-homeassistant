"""Check the spelling stored on disk before treating a journal as absent."""

import os
from pathlib import Path


def has_alias(parent: Path, *names: str) -> bool:
    """Detect renamed or duplicate files across case-sensitive volume changes."""
    expected = {name.casefold(): name for name in names}
    try:
        entries = os.scandir(parent)
    except FileNotFoundError:
        return False
    with entries:
        for item in entries:
            exact = expected.get(item.name.casefold())
            if exact is not None and exact != item.name:
                return True
    return False
