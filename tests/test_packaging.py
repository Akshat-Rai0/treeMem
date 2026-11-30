"""Packaging regression tests for bundled package data."""

from importlib.resources import files

import treemem


def test_dashboard_static_assets_are_packaged():
    static = files("treemem.dashboard").joinpath("static")
    for name in ("index.html", "app.js", "styles.css", "cytoscape.min.js"):
        assert static.joinpath(name).is_file(), name


def test_demo_vault_is_packaged():
    demo = files("treemem").joinpath("demo").joinpath("sample_memory")
    assert demo.is_dir()
    assert demo.joinpath("summary.md").is_file()
    assert demo.joinpath("identity").joinpath("summary.md").is_file()
    assert demo.joinpath("log").joinpath("2026-10-23.md").is_file()


def test_version_is_exported():
    assert treemem.__version__ == "0.1.2"
