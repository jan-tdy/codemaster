import pytest

from codemaster import system_packages


@pytest.mark.parametrize(
    "backend",
    [
        system_packages.AptBackend,
        system_packages.SnapBackend,
        system_packages.FlatpakBackend,
    ],
)
def test_package_search_propagates_command_errors(monkeypatch, backend):
    def fail(_args, **_kwargs):
        raise RuntimeError("network unavailable")

    monkeypatch.setattr(system_packages, "_run", fail)

    with pytest.raises(RuntimeError, match="network unavailable"):
        backend.search("example")
