"""Issue #67: community-catalog publisher/repo are untrusted and must be
validated before use in URLs and filesystem paths."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt5.QtWidgets import QApplication  # noqa: E402

_app = QApplication.instance() or QApplication([])

from codemaster.catalog_loader import CatalogLoader  # noqa: E402
from codemaster.git_worker import GitWorker  # noqa: E402
from codemaster.validation import (  # noqa: E402
    is_inside, is_valid_publisher, is_valid_repo, safe_repo_root,
)

BAD_REPOS = ["", ".", "..", "../x", "a/b", "a\\b", "/abs", "x" * 101,
             "../../../repos/o/r", "a b", "a:b", "a?b", None, 5]
BAD_PUBLISHERS = ["", ".", "..", "../x", "a/b", "a\\b", "/abs", "-lead",
                  "x" * 40, "a_b", "a.b", None]


@pytest.mark.parametrize("v", BAD_REPOS)
def test_bad_repo_rejected(v):
    assert not is_valid_repo(v)


@pytest.mark.parametrize("v", BAD_PUBLISHERS)
def test_bad_publisher_rejected(v):
    assert not is_valid_publisher(v)


@pytest.mark.parametrize("pub,repo", [("jan-tdy", "codemaster"),
                                      ("a", "r.e_p-o"), ("A1-b", ".github")])
def test_good_names_accepted(pub, repo):
    assert is_valid_publisher(pub) and is_valid_repo(repo)


def test_safe_repo_root_contained(tmp_path):
    assert safe_repo_root(tmp_path, "pub", "repo") == tmp_path / "pub" / "repo"
    assert safe_repo_root(tmp_path, "..", "repo") is None
    assert safe_repo_root(tmp_path, "pub", "..") is None
    assert safe_repo_root(tmp_path, "pub", "../x") is None


def test_safe_repo_root_rejects_symlink_escape(tmp_path):
    base = tmp_path / "apps"
    outside = tmp_path / "outside"
    (base / "pub").mkdir(parents=True)
    outside.mkdir()
    (base / "pub" / "repo").symlink_to(outside)
    assert safe_repo_root(base, "pub", "repo") is None


def test_is_inside_resolves_dotdot(tmp_path):
    base = tmp_path / "apps"
    base.mkdir()
    assert is_inside(base, base / "p" / "r")
    assert not is_inside(base, base / "p" / ".." / ".." / "x")
    assert not is_inside(base, base)


class _Resp:
    def __init__(self, status_code, payload=None):
        self.status_code = status_code
        self._payload = payload
        self.headers = {}

    def json(self):
        return self._payload


class _Session:
    def __init__(self):
        self.urls = []

    def get(self, url, headers=None, timeout=None):
        self.urls.append(url)
        if url == "https://example.invalid/entry.json":
            return _Resp(200, self.meta)
        return _Resp(200, {"default_branch": "main", "private": False,
                           "pushed_at": "2024-01-01"})


@pytest.mark.parametrize("pub,repo", [("..", "r"), ("p", ".."),
                                      ("p", "../../../repos/o/r"),
                                      ("p/q", "r")])
def test_scan_community_entry_drops_unsafe_entry(pub, repo):
    loader = CatalogLoader("jan-tdy", "main", "")
    session = _Session()
    session.meta = {"publisher": pub, "repo": repo,
                    "apps": [{"id": "a", "name": "A"}]}
    loader.session = session
    out = loader._scan_community_entry(
        {"path": "catalog/x.json", "sha": "s",
         "download_url": "https://example.invalid/entry.json"})
    assert out == []
    # No API request was ever built from the unsafe values.
    assert session.urls == ["https://example.invalid/entry.json"]


def test_git_worker_refuses_unsafe_clone(tmp_path):
    worker = GitWorker("install", "..", "../x", tmp_path / "x", "main")
    with pytest.raises(RuntimeError, match="invalid publisher/repo"):
        worker._clone("main")
    assert not (tmp_path / "x").exists()


def test_is_inside_does_not_follow_final_symlink_when_asked(tmp_path):
    base = tmp_path / "apps"
    (base / "p").mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    link = base / "p" / "repo-old"
    link.symlink_to(outside)
    assert not is_inside(base, link)
    assert is_inside(base, link, follow_final=False)
    assert not is_inside(base, base / "p" / ".." / ".." / "x",
                         follow_final=False)
