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
    """A home whose config enables *names*; an empty bundled dir (``tmp_path/bundled``), no entry-point
    plugins; cwd is a project dir."""
    home = get_hermes_home()
    project = tmp_path / "project"
    project.mkdir()
    (tmp_path / "bundled").mkdir()
    monkeypatch.chdir(project)
    monkeypatch.setattr(plugin_loader, "get_bundled_plugins_dir", lambda: tmp_path / "bundled")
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


def _listed_source(name, capsys):
    """Source of *name* in ``hermes plugins list --json`` and in the resolver enable/disable/show use."""
    entry = plugins_cmd._find_plugin_entry(name)
    return _listed(capsys)[name]["source"], entry[3] if entry else None


@pytest.mark.parametrize("project_dir, project_manifest", [
    ("shared", "name: [\n"),  # the loader drops an unparsable project copy before picking winners
    (".install-staging", "name: shared\n"),  # staging dirs are never plugins
])
def test_project_copy_the_loader_ignores_does_not_displace_the_user_plugin(
        plugin_home, monkeypatch, capsys, project_dir, project_manifest):
    home, project, enable = plugin_home
    monkeypatch.setenv("HERMES_ENABLE_PROJECT_PLUGINS", "1")
    _write_plugin(home / "plugins", "shared", "name: shared\nversion: 1.0.0\n")
    _write_plugin(project / ".hermes" / "plugins", project_dir, project_manifest)
    enable("shared", ".install-staging")

    loaded = _loaded_by_runtime()
    assert loaded["shared"]["source"] == "user" and ".install-staging" not in loaded
    assert _listed_source("shared", capsys) == ("user", "user")
    assert ".install-staging" not in _listed(capsys)


def test_project_dir_claiming_a_bundled_name_does_not_replace_it(plugin_home, monkeypatch, tmp_path, capsys):
    _home, project, enable = plugin_home
    monkeypatch.setenv("HERMES_ENABLE_PROJECT_PLUGINS", "1")
    _write_plugin(tmp_path / "bundled", "real", "name: real\n")
    _write_plugin(project / ".hermes" / "plugins", "other-dir", "name: real\n")
    enable("real")

    assert _loaded_by_runtime()["real"]["source"] == "bundled"
    assert _listed_source("real", capsys) == ("bundled", "bundled")


def test_unparsable_bundled_copy_does_not_block_a_project_plugin(plugin_home, monkeypatch, tmp_path, capsys):
    _home, project, enable = plugin_home
    monkeypatch.setenv("HERMES_ENABLE_PROJECT_PLUGINS", "1")
    _write_plugin(tmp_path / "bundled", "alias", "name: [\n")
    _write_plugin(project / ".hermes" / "plugins", "valid", "name: alias\n")
    enable("alias")

    assert _loaded_by_runtime()["alias"]["source"] == "project"
    assert _listed_source("alias", capsys) == ("project", "project")


def test_bundled_fallback_is_not_labelled_with_the_unparsable_user_copy_pin(
        plugin_home, monkeypatch, tmp_path, capsys):
    home, _project, enable = plugin_home
    _write_plugin(tmp_path / "bundled", "real", "name: real\n")
    _write_plugin(home / "plugins", "real", "name: [\n")
    monkeypatch.setattr(plugins_cmd, "_read_install_metadata",
                        lambda: {"real": {"pinned": True, "revision": "a" * 40}})
    enable("real")

    assert _loaded_by_runtime()["real"]["source"] == "bundled"
    assert _listed(capsys)["real"]["source"] == "bundled"


def test_project_plugin_is_not_labelled_with_the_user_copy_pin(plugin_home, monkeypatch, capsys):
    home, project, enable = plugin_home
    monkeypatch.setenv("HERMES_ENABLE_PROJECT_PLUGINS", "1")
    _write_plugin(home / "plugins", "pinned", "name: pinned\n")
    _write_plugin(project / ".hermes" / "plugins", "pinned", "name: pinned\n")
    monkeypatch.setattr(plugins_cmd, "_read_install_metadata",
                        lambda: {"pinned": {"pinned": True, "revision": "a" * 40}})
    enable("pinned")

    assert _loaded_by_runtime()["pinned"]["source"] == "project"
    assert _listed(capsys)["pinned"]["source"] == "project"


def test_project_plugins_stay_unlisted_without_the_opt_in(plugin_home, monkeypatch, capsys):
    home, project, enable = plugin_home
    monkeypatch.delenv("HERMES_ENABLE_PROJECT_PLUGINS", raising=False)
    _write_plugin(project / ".hermes" / "plugins", "repo-tools", "name: repo-tools\n")
    _write_plugin(home / "plugins", "healthy", "name: healthy\n")
    enable("repo-tools", "healthy")

    assert "repo-tools" not in _loaded_by_runtime()
    assert "repo-tools" not in _listed(capsys)
    assert plugins_cmd._resolve_plugin_key("repo-tools") is None


@pytest.mark.parametrize("manifest", ["name: [\n", "- just\n- a list\n"])
def test_enabled_plugin_with_unparsable_manifest_is_not_reported_enabled(plugin_home, capsys, manifest):
    home, _project, enable = plugin_home
    _write_plugin(home / "plugins", "broken-manifest", manifest)
    _write_plugin(home / "plugins", "healthy", "name: healthy\nversion: 1.0.0\n")
    enable("broken-manifest", "healthy")

    loaded = _loaded_by_runtime()
    assert "broken-manifest" not in loaded and loaded["healthy"]["enabled"]

    listed = _listed(capsys)
    assert listed["broken-manifest"]["status"] == "invalid manifest"
    assert listed["healthy"]["status"] == "enabled"

    plugins_cmd.cmd_list(_args())
    table = capsys.readouterr().out
    assert "broken-manifest is enabled but does not load" in table
    assert "plugin.yaml" in table

    plugins_cmd.cmd_show("broken-manifest")
    shown = capsys.readouterr().out
    assert "Status: invalid manifest" in shown
    assert "Manifest error:" in shown


@pytest.mark.parametrize("manifest", ["[]\n", "\n", "false\n"])
def test_empty_manifest_the_loader_accepts_stays_enabled(plugin_home, capsys, manifest):
    home, _project, enable = plugin_home
    _write_plugin(home / "plugins", "empty-manifest", manifest)
    enable("empty-manifest")

    assert _loaded_by_runtime()["empty-manifest"]["enabled"]
    assert _listed(capsys)["empty-manifest"]["status"] == "enabled"


def test_unparsable_user_copy_does_not_hide_the_bundled_plugin_the_loader_loads(plugin_home, tmp_path, capsys):
    home, _project, enable = plugin_home
    _write_plugin(tmp_path / "bundled", "both", "name: both\n")
    _write_plugin(home / "plugins", "both", "name: [\n")
    enable("both")

    assert _loaded_by_runtime()["both"]["source"] == "bundled"
    row = _listed(capsys)["both"]
    assert (row["source"], row["status"]) == ("bundled", "enabled")


@pytest.mark.parametrize("fmt", [{"json": True}, {"plain": True}])
def test_machine_readable_list_reports_the_parse_error_on_stderr(plugin_home, capsys, fmt):
    home, _project, enable = plugin_home
    _write_plugin(home / "plugins", "broken-manifest", "- just\n- a list\n")
    enable("broken-manifest")

    capsys.readouterr()
    plugins_cmd.cmd_list(_args(**fmt))
    captured = capsys.readouterr()
    assert "invalid manifest" in captured.out
    assert "broken-manifest" in captured.err and "mapping" in captured.err
    if fmt.get("json"):
        json.loads(captured.out)


def test_disabled_plugin_with_unparsable_manifest_keeps_its_status(plugin_home, capsys):
    home, _project, _enable = plugin_home
    _write_plugin(home / "plugins", "broken-manifest", "name: [\n")
    (home / "config.yaml").write_text("plugins:\n  disabled: [broken-manifest]\n", encoding="utf-8")

    assert _listed(capsys)["broken-manifest"]["status"] == "disabled"
