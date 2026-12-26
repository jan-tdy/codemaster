"""Strict validation of untrusted catalog identifiers.

``publisher`` and ``repo`` come from community ``catalog/*.json`` submissions
(anyone with a GitHub account) and end up in API URLs, clone URLs and
on-disk paths, so they are checked against a strict allowlist and every
derived path is checked for containment before use.
"""

import re
from pathlib import Path

# GitHub login: alphanumerics and single hyphens, max 39 chars.
_PUBLISHER_RE = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})")
# GitHub repo name: alphanumerics, '.', '_', '-', max 100 chars.
_REPO_RE = re.compile(r"[A-Za-z0-9._-]{1,100}")


def is_valid_publisher(value):
    return (isinstance(value, str)
            and _PUBLISHER_RE.fullmatch(value) is not None)


def is_valid_repo(value):
    return (isinstance(value, str)
            and value not in (".", "..")
            and _REPO_RE.fullmatch(value) is not None)


def is_valid_publisher_repo(publisher, repo):
    return is_valid_publisher(publisher) and is_valid_repo(repo)


def safe_repo_root(base_dir, publisher, repo):
    """``base_dir/publisher/repo`` if both names are valid and the resolved
    result stays strictly inside ``base_dir``; otherwise ``None``."""
    if not is_valid_publisher_repo(publisher, repo):
        return None
    base = Path(base_dir).resolve()
    candidate = (base / publisher / repo).resolve()
    if base not in candidate.parents:
        return None
    return base / publisher / repo


def is_inside(base_dir, path):
    """Whether ``path`` resolves to somewhere strictly inside ``base_dir``
    (symlinks and ``..`` segments are resolved, unlike a lexical check)."""
    try:
        return Path(base_dir).resolve() in Path(path).resolve().parents
    except (OSError, RuntimeError):
        return False
