from unittest.mock import patch

from codemaster import system_packages as packages


def test_all_system_package_mutations_wait_without_timeout():
    operations = (
        (packages.AptBackend, "install", "pkg"),
        (packages.AptBackend, "update", "pkg"),
        (packages.AptBackend, "remove", "pkg"),
        (packages.SnapBackend, "install", "pkg"),
        (packages.SnapBackend, "update", "pkg"),
        (packages.SnapBackend, "remove", "pkg"),
        (packages.FlatpakBackend, "install", "org.example.App"),
        (packages.FlatpakBackend, "update", "org.example.App"),
        (packages.FlatpakBackend, "remove", "org.example.App"),
    )

    for backend, action, package_id in operations:
        with patch.object(packages.shutil, "which", return_value="/usr/bin/pkexec"):
            with patch.object(packages, "_run") as run:
                getattr(backend, action)(package_id)

        mutation_call = run.call_args
        assert mutation_call is not None
        assert "timeout" in mutation_call.kwargs
        assert mutation_call.kwargs["timeout"] is None
