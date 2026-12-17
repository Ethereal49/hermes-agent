"""`hermes plugins list` / `show` agree with what the plugin loader would load from the same process."""

import argparse
import json

import pytest

from hermes_cli import plugins as plugin_loader
from hermes_cli import plugins_cmd, plugins_cmd_catalog
from hermes_constants import get_hermes_home


def _args(**kwargs):
    defaults = {"enabled": False, "user": False, "no_bundled": False, "plain": False, "json": False}
    defaults.update(kwargs)
    return argparse.Namespace(**defaults)


def _write_plugin(root, name, manifest):
    plugin_dir = root / name
    plugin_dir.mkdir(parents=True)
    (plugin_dir / "plugin.yaml").write_text(manifest, encoding="utf-8")
    (plugin_dir / "__init__.py").write_text("def register(ctx):\n    pass\n", encoding="utf-8")
    return plugin_dir


@pytest.fixture
def plugin_home(monkeypatch, tmp_path):
    """A home whose config enables *names*; no bundled or entry-point plugins; cwd is a project dir."""
    home = get_hermes_home()
    project = tmp_path / "project"
    project.mkdir()
    monkeypatch.chdir(project)
    monkeypatch.setattr(plugin_loader, "get_bundled_plugins_dir", lambda: tmp_path / "no-bundled")
    monkeypatch.setattr(plugin_loader, "discover_entrypoint_manifests", list)
    monkeypatch.setattr(plugins_cmd_catalog, "resolved_removed_entries", dict)

    def enable(*names):
        (home / "config.yaml").write_text(
            "plugins:\n  enabled: [" + ", ".join(names) + "]\n", encoding="utf-8")

    return home, project, enable


def _loaded_by_runtime():
    manager = plugin_loader.PluginManager()
    manager._discover_and_load_inner()
    return {p["key"]: p for p in manager.list_plugins()}


def _listed(capsys):
    capsys.readouterr()
    plugins_cmd.cmd_list(_args(json=True))
    return {row["name"]: row for row in json.loads(capsys.readouterr().out)}


def test_project_plugin_the_loader_loads_is_listed_and_resolvable(plugin_home, monkeypatch, capsys):
    _home, project, enable = plugin_home
    monkeypatch.setenv("HERMES_ENABLE_PROJECT_PLUGINS", "1")
    _write_plugin(project / ".hermes" / "plugins", "repo-tools", "name: repo-tools\nversion: 1.0.0\n")
    enable("repo-tools")

    loaded = _loaded_by_runtime()
    assert loaded["repo-tools"]["source"] == "project" and loaded["repo-tools"]["enabled"]

    listed = _listed(capsys)
    assert listed["repo-tools"]["source"] == "project"
    assert listed["repo-tools"]["status"] == "enabled"
    # enable/disable/show resolve names through the same discovery.
    assert plugins_cmd._resolve_plugin_key("repo-tools") == "repo-tools"


def test_project_plugins_stay_unlisted_without_the_opt_in(plugin_home, monkeypatch, capsys):
    home, project, enable = plugin_home
    monkeypatch.delenv("HERMES_ENABLE_PROJECT_PLUGINS", raising=False)
    _write_plugin(project / ".hermes" / "plugins", "repo-tools", "name: repo-tools\n")
    _write_plugin(home / "plugins", "healthy", "name: healthy\n")
    enable("repo-tools", "healthy")

    assert "repo-tools" not in _loaded_by_runtime()
    assert "repo-tools" not in _listed(capsys)
    assert plugins_cmd._resolve_plugin_key("repo-tools") is None
