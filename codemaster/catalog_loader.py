"""Discovers every git-backed app Code Master knows how to install:
  1. every repo the configured GitHub account owns that ships a
     ``codemaster-metadata.json`` (the original jan-tdy scan), and
  2. the community catalog â€” one ``catalog/<name>.json`` file per
     submission, living in this project's own repository, each a complete
     ``codemaster-metadata.json``-shaped description of an app hosted
     anywhere on GitHub (not necessarily by the configured account).

Both produce the same "git" backend app dicts; apt/snap/flatpak apps are
discovered separately by ``system_packages`` and merged in by the caller.
"""

import time
import re
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests
from PyQt5.QtCore import QThread, pyqtSignal

from .constants import (
    COMMUNITY_CATALOG_BRANCH, COMMUNITY_CATALOG_DIR, COMMUNITY_CATALOG_OWNER,
    COMMUNITY_CATALOG_REPO, METADATA_FILE,
)


def _is_valid_publisher(publisher):
    return bool(publisher and re.match(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$", publisher))


def _is_valid_repo(repo):
    return bool(repo and repo not in (".", "..") and re.match(r"^[A-Za-z0-9._-]{1,100}$", repo))


class _TransientFetchError(Exception):
    """A sub-fetch (release/commit/icon) failed with something other than
    a definitive 404 ("not present") - a rate limit, 5xx, or network
    error. Distinguishing this from "repo genuinely has none" is what lets
    the caller mark the repo's apps incomplete instead of caching the
    failure as if it were a real answer (see issue #29)."""


class CatalogLoader(QThread):
    """Discover every app published through codemaster-metadata.json."""
    loaded = pyqtSignal(list)
    failed = pyqtSignal(str)
    status = pyqtSignal(str)

    # How many repos to scan over the network at once. GitHub's REST API
    # has no documented hard cap on concurrent requests, but a very high
    # number risks tripping its secondary (abuse) rate limit â€” 8 keeps
    # scans fast without doing that.
    MAX_PARALLEL_SCANS = 8

    def __init__(self, username, branch, token="", cached_apps=None):
        super().__init__()
        self.username = username
        self.branch = branch
        self.token = token
        # A shared Session reuses TCP/TLS connections across the parallel
        # scan requests below instead of opening a fresh one per call.
        self.session = requests.Session()
        # Apps from the last successful scan, grouped by repo, so a repo
        # whose `pushed_at` hasn't moved since then can be skipped
        # entirely instead of re-fetching metadata/release/commit/icon.
        self._cache_by_repo = {}
        # Community catalog entries are cached by their catalog/*.json file
        # path, keyed on that file's own content hash plus the *target*
        # repo's pushed_at, since either one changing means a rescan.
        self._community_cache = {}
        # Only ever flips to True and is only read for a user-facing
        # status message, so a benign race between parallel scan workers
        # (reporting twice, or a hair later than the first 403) is fine -
        # it doesn't gate caching or correctness.
        self._rate_limit_reported = False
        for app in cached_apps or []:
            if app.get("catalog_source") == "community":
                path = app.get("catalog_file")
                if not path:
                    continue
                entry = self._community_cache.setdefault(path, {
                    "file_sha": app.get("catalog_file_sha"),
                    "repo_pushed_at": app.get("repo_pushed_at"),
                    "apps": [],
                })
                entry["apps"].append(app)
            # A pre-v2 on-disk cache has no "publisher" field at all â€” its
            # apps carry the old two-segment "repo/id" key, which can never
            # match an installed.json record migrated to "publisher/repo/id".
            # Excluding those from the reuse cache forces one real rescan
            # per repo after the upgrade (same as a repo that's actually
            # changed), which is what regenerates a correctly-keyed entry;
            # reusing them verbatim would otherwise keep every previously
            # installed app looking "not installed" forever, since a repo
            # whose pushed_at hasn't moved is never rescanned again.
            elif app.get("repo_pushed_at") and app.get("repo") and app.get("publisher"):
                self._cache_by_repo.setdefault(app["repo"], []).append(app)

    # -- shared GitHub plumbing -------------------------------------- #
    def _headers(self):
        """Build the optional GitHub API authorization headers."""
        return {"Authorization": f"token {self.token}"} if self.token else {}

    def _rate_limit_error(self, resp):
        """The actionable RuntimeError for a 403 response that has
        exhausted the GitHub API rate limit, or None if this isn't that."""
        if resp.status_code == 403 and \
                resp.headers.get("X-RateLimit-Remaining") == "0":
            when = ""
            reset = resp.headers.get("X-RateLimit-Reset")
            if reset:
                try:
                    when = (" It resets at "
                            f"{time.strftime('%H:%M', time.localtime(int(reset)))}.")
                except (ValueError, OSError, OverflowError):
                    pass
            hint = ("Add a GitHub token in Manual & Settings â†’ GitHub "
                    "token to raise the limit." if not self.token else
                    "Your configured GitHub token has also hit its rate "
                    "limit â€” try again later.")
            return RuntimeError(f"GitHub API rate limit reached.{when} {hint}")
        return None

    def _raise_for_status(self, resp):
        """Raise an actionable error when GitHub API rate limits are
        exhausted."""
        err = self._rate_limit_error(resp)
        if err:
            raise err
        resp.raise_for_status()

    def _report_rate_limit(self, resp):
        """Surface a rate-limited 403 via the status line instead of
        raising, for sub-fetches that shouldn't abort the whole scan just
        because one repo's release/commit/icon call got rate-limited."""
        err = self._rate_limit_error(resp)
        if err and not self._rate_limit_reported:
            self._rate_limit_reported = True
            self.status.emit(str(err))

    def _authenticated_login(self):
        """Determine the GitHub account associated with the configured
        token, or None if it cannot be determined."""
        try:
            resp = self.session.get("https://api.github.com/user",
                                headers=self._headers(), timeout=20)
            resp.raise_for_status()
            return resp.json().get("login", "")
        except requests.RequestException:
            return None

    def _list_repos(self):
        """List non-archived repositories owned by the configured GitHub
        user.

        Returns:
            list[tuple[str, str, bool, str]]: Repository name, default
            branch, private status, and last-push timestamp (used to skip
            re-scanning repos that haven't changed) for each owned,
            non-archived repository.
        """
        repos, page = [], 1
        use_user_repos = False
        if self.token:
            auth_login = self._authenticated_login()
            use_user_repos = bool(auth_login) and \
                auth_login.lower() == self.username.lower()
        if use_user_repos:
            url_base = "https://api.github.com/user/repos"
            extra = "&affiliation=owner&visibility=all"
        else:
            url_base = f"https://api.github.com/users/{self.username}/repos"
            extra = ""
        while True:
            url = f"{url_base}?per_page=100&page={page}{extra}"
            resp = self.session.get(url, headers=self._headers(), timeout=20)
            self._raise_for_status(resp)
            chunk = resp.json()
            if not chunk:
                break
            for r in chunk:
                # Archived repos are frozen (read-only) on GitHub, so their
                # published apps can't change either â€” skip scanning them.
                if r.get("archived"):
                    continue
                owner = (r.get("owner") or {}).get("login", "")
                if use_user_repos and owner.lower() != self.username.lower():
                    continue
                name = r["name"]
                if not _is_valid_repo(name):
                    continue
                repos.append((name, r.get("default_branch", "main"),
                             bool(r.get("private")), r.get("pushed_at", "")))
            if len(chunk) < 100:
                break
            page += 1
        return repos

    def _scan_community_entry(self, item):
        """Scan a single community catalog submission file."""
        path = item.get("path")
        sha = item.get("sha")
        if not path or not sha or not path.endswith(".json"):
            return None

        # Fetch catalog entry file content
        try:
            resp = self.session.get(
                f"https://raw.githubusercontent.com/{COMMUNITY_CATALOG_OWNER}/{COMMUNITY_CATALOG_REPO}/{COMMUNITY_CATALOG_BRANCH}/{path}",
                headers=self._headers(), timeout=20,
            )
            if resp.status_code != 200:
                return None
            meta = resp.json()
        except Exception:
            return None

        if not isinstance(meta, dict):
            return None

        publisher = meta.get("publisher")
        repo = meta.get("repo")
        if not _is_valid_publisher(publisher) or not _is_valid_repo(repo):
            return None

        # Rest of scan logic for community entry...
        cached = self._community_cache.get(path)
        # (existing scan logic continues)
