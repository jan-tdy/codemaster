"""Issue #60: transient failures while loading the community catalog or a
repo's metadata must not silently drop apps from the catalog."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
import requests

# Same headless setup as test_logic.py so Qt is initialised consistently
# whichever test module is collected first.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt5.QtWidgets import QApplication  # noqa: E402

_app = QApplication.instance() or QApplication([])

from codemaster.catalog_loader import CatalogLoader, _TransientFetchError  # noqa: E402


class _Resp:
    def __init__(self, status_code, payload=None, headers=None):
        self.status_code = status_code
        self._payload = payload
        self.headers = headers or {}

    def json(self):
        return self._payload


class _Session:
    """Maps url substring -> response or exception."""

    def __init__(self, routes):
        self.routes = routes

    def get(self, url, headers=None, timeout=None):
        for key, val in self.routes.items():
            if key in url:
                if isinstance(val, Exception):
                    raise val
                return val
        return _Resp(404)


def _loader(routes=None, cached=None):
    loader = CatalogLoader("jan-tdy", "main", "", cached_apps=cached)
    loader.session = _Session(routes or {})
    return loader


def _community_app(path="catalog/a.json"):
    return {"backend": "git", "key": "pub/repo/a", "publisher": "pub",
            "repo": "repo", "id": "a", "name": "A", "category": "Other",
            "catalog_source": "community", "catalog_file": path,
            "catalog_file_sha": "old", "repo_pushed_at": "2020-01-01"}


@pytest.mark.parametrize("resp", [_Resp(503), _Resp(429),
                                  _Resp(403, headers={"X-RateLimit-Remaining": "0"}),
                                  requests.ConnectionError("down")])
def test_list_community_files_raises_on_transient_failure(resp):
    loader = _loader({"/contents/": resp})
    with pytest.raises(_TransientFetchError):
        loader._list_community_files()


def test_list_community_files_404_means_no_catalog():
    assert _loader({"/contents/": _Resp(404)})._list_community_files() == []


def test_scan_community_catalog_keeps_cached_apps_when_listing_fails():
    cached = [_community_app()]
    loader = _loader({"/contents/": _Resp(503)}, cached=cached)
    assert loader._scan_community_catalog() == cached


def test_fetch_repo_info_404_is_none_but_5xx_is_transient():
    assert _loader({"/repos/": _Resp(404)})._fetch_repo_info("p", "r") is None
    with pytest.raises(_TransientFetchError):
        _loader({"/repos/": _Resp(502)})._fetch_repo_info("p", "r")
    with pytest.raises(_TransientFetchError):
        _loader({"/repos/": requests.Timeout()})._fetch_repo_info("p", "r")


def test_fetch_metadata_404_is_none_but_transient_raises():
    assert _loader({"raw.githubusercontent": _Resp(404)}) \
        ._fetch_metadata("p", "r", "main") == (None, None)
    with pytest.raises(_TransientFetchError):
        _loader({"raw.githubusercontent": _Resp(429)}) \
            ._fetch_metadata("p", "r", "main")
    with pytest.raises(_TransientFetchError):
        _loader({"raw.githubusercontent": requests.ConnectionError()}) \
            ._fetch_metadata("p", "r", "main")


def test_scan_repo_keeps_cached_apps_on_transient_metadata_failure():
    cached = [{"repo": "r", "publisher": "jan-tdy", "id": "x",
               "repo_pushed_at": "old"}]
    loader = _loader({"raw.githubusercontent": _Resp(503)}, cached=cached)
    assert loader._scan_repo("r", "main", False, "new") == cached


def test_scan_repo_without_cache_returns_empty_on_transient_failure():
    loader = _loader({"raw.githubusercontent": _Resp(503)})
    assert loader._scan_repo("r", "main", False, "new") == []


def test_community_entry_falls_back_to_cache_when_download_fails():
    cached = [_community_app()]
    entry = {"path": "catalog/a.json", "sha": "new", "download_url": "https://dl/a"}
    loader = _loader({"https://dl/a": _Resp(500)}, cached=cached)
    assert loader._scan_community_entry(entry) == cached
    loader = _loader({"https://dl/a": requests.ConnectionError()}, cached=cached)
    assert loader._scan_community_entry(entry) == cached


def test_community_entry_falls_back_to_cache_when_repo_info_fails():
    cached = [_community_app()]
    entry = {"path": "catalog/a.json", "sha": "new", "download_url": "https://dl/a"}
    meta = {"publisher": "pub", "repo": "repo", "apps": [{"id": "a"}]}
    loader = _loader({"https://dl/a": _Resp(200, meta),
                      "/repos/pub/repo": _Resp(503)}, cached=cached)
    assert loader._scan_community_entry(entry) == cached


def test_community_entry_definitive_404_still_drops_apps():
    cached = [_community_app()]
    entry = {"path": "catalog/a.json", "sha": "new", "download_url": "https://dl/a"}
    meta = {"publisher": "pub", "repo": "repo", "apps": [{"id": "a"}]}
    assert _loader({"https://dl/a": _Resp(404)}, cached=cached) \
        ._scan_community_entry(entry) == []
    assert _loader({"https://dl/a": _Resp(200, meta),
                    "/repos/pub/repo": _Resp(404)}, cached=cached) \
        ._scan_community_entry(entry) == []
