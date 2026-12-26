from __future__ import annotations

import json
import zipfile
from pathlib import Path

from typer.testing import CliRunner

from agentpack.cli import app
from agentpack.core.builder import build
from agentpack.core.package_docs import write_guides


def _zip(path: Path, member: str, data: dict) -> None:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(member, json.dumps(data))


def test_target_install_writes_guides_from_package_files_only(tmp_path: Path):
    packages = tmp_path / "packages"
    packages.mkdir()
    _zip(
        packages / "claude-code-win-demo-1.2.3.zip",
        ".claude-plugin/marketplace.json",
        {"name": "demo-marketplace", "plugins": [{"name": "demo-plugin"}]},
    )
    _zip(
        packages / "claude-code-cli-linux-demo-1.2.3.zip",
        ".claude-plugin/marketplace.json",
        {"name": "demo-marketplace", "plugins": [{"name": "demo-plugin"}]},
    )
    _zip(
        packages / "codex-marketplace-1.2.3.zip",
        ".agents/plugins/marketplace.json",
        {"name": "demo-marketplace", "plugins": [{"name": "demo-plugin"}]},
    )
    _zip(packages / "copilot-1.2.3.zip", "plugin.json", {"name": "demo-plugin"})
    _zip(packages / "copilot-cli-win-demo-1.2.3.zip", "plugin.json", {"name": "demo-cli"})
    _zip(packages / "copilot-cli-linux-demo-1.2.3.zip", "plugin.json", {"name": "demo-cli"})
    _zip(packages / "universal-1.2.3.zip", "plugin.json", {})
    _zip(
        packages / "claude-desktop-demo-http-1.2.3.mcpb",
        "manifest.json",
        {"server": {"mcp_config": {"command": "bridge.exe"}}},
    )
    (packages / "claude-desktop-cowork-plugin-1.2.3.plugin").write_bytes(b"plugin")

    result = CliRunner().invoke(app, ["target-install", str(packages)])
    assert result.exit_code == 0, result.output
    markdown = (packages / "INSTALL.md").read_text(encoding="utf-8")
    html = (packages / "INSTALL.html").read_text(encoding="utf-8")
    assert "demo-plugin@demo-marketplace" in markdown
    assert "### CLI (Windows)" in markdown
    assert "### CLI (Linux)" in markdown
    assert "MCP extension (HTTP)" in markdown
    assert "Settings → Customize → Connectors" in markdown
    assert "Needs Approval" in markdown
    assert "Always allow" in markdown
    assert "GitHub Copilot CLI" in markdown
    assert "copilot plugin install" in markdown
    assert "copilot plugin update demo-cli" in markdown
    assert "$env:COPILOT_HOME" in markdown
    assert 'export COPILOT_HOME="$HOME/.copilot-plugin-test"' in markdown
    assert "claude --plugin-dir" in markdown
    assert "exit Copilot CLI completely" in markdown
    assert "## Claude Code (CLI and IDE extension)" in markdown
    assert "## VS Code GitHub Copilot extension" in markdown
    assert "## GitHub Copilot CLI" in markdown
    assert "### GitHub Copilot App (UI)" in markdown
    assert "search for `demo-cli` and check that it stays on" in markdown
    assert "agentpack" not in markdown.lower()
    assert html.count("<h2>Available packages</h2>") == 1
    assert "demo-plugin@demo-marketplace" in html
    assert "<h3>CLI (Windows)</h3>" in html
    assert "<h3>CLI (Linux)</h3>" in html
    assert "Settings → Customize → Connectors" in html
    assert "<h2>Claude Code (CLI and IDE extension)</h2>" in html
    assert "<h2>VS Code GitHub Copilot extension</h2>" in html
    assert "<h2>GitHub Copilot CLI</h2>" in html
    assert "<h2>GitHub Copilot App (UI)</h2>" in html
    assert "search for <code>demo-cli</code> and check that it stays on" in html
    assert 'href="ghapp://plugins/install?source=demo-cli%40demo-cli"' in html
    assert "ghapp://plugins/install?source=demo-cli%40demo-cli" in markdown
    assert "Start-Process" not in markdown + html
    assert "copilot plugin update demo-cli" in html
    assert "$env:COPILOT_HOME" in html
    assert 'export COPILOT_HOME="$HOME/.copilot-plugin-test"' in html
    assert "claude --plugin-dir" in html
    assert "exit Copilot CLI completely" in html
    assert "GitHub Copilot App (UI)" in html
    assert "Customize" in html
    assert "Installed" in html
    assert "+ Add Plugin" in html
    assert "Manage Marketplaces" in html
    assert "Source" in html


def test_vscode_copilot_guide_lists_http_and_stdio_archives(tmp_path: Path):
    packages = tmp_path / "packages"
    packages.mkdir()
    archives = [
        "copilot-win-stdio-1.0.0.zip",
        "copilot-win-http-127.0.0.1-1.0.0.zip",
    ]
    for name in archives:
        _zip(packages / name, "plugin.json", {"name": "demo"})

    markdown, html, _ = write_guides(packages)
    for path in (markdown, html):
        text = path.read_text(encoding="utf-8")
        for name in archives:
            assert text.count(name) == 2
        assert "Chat: Install Plugin from Source" in text
        assert "Do not add the folder as a marketplace" in text
        assert "Developer: Reload Window" in text


def test_docs_command_updates_guides(tmp_path: Path):
    packages = tmp_path / "packages"
    packages.mkdir()
    _zip(packages / "copilot-cli-stdio-1.0.0.zip", "plugin.json", {"name": "demo-cli"})

    result = CliRunner().invoke(app, ["docs", str(packages)])
    assert result.exit_code == 0, result.output
    assert (packages / "INSTALL.md").is_file()
    assert (packages / "INSTALL.html").is_file()

    result_alias = CliRunner().invoke(app, ["update-docs", str(packages)])
    assert result_alias.exit_code == 0, result_alias.output


def test_copilot_app_guide_turns_on_the_mcp_server_only_when_there_is_one(tmp_path):
    for folder, servers in (("mcp", {"demo-server": {"command": "x"}}), ("skills", {})):
        packages = tmp_path / folder
        packages.mkdir()
        with zipfile.ZipFile(packages / "copilot-cli-win-demo-1.2.3.zip", "w") as archive:
            archive.writestr("plugin.json", json.dumps({"name": "demo-cli"}))
            if servers:
                archive.writestr(".mcp.json", json.dumps({"mcpServers": servers}))
        markdown, html, _ = write_guides(packages)
        md_text = markdown.read_text(encoding="utf-8")
        html_text = html.read_text(encoding="utf-8")
        assert ("Customize → MCP → Installed" in md_text) is bool(servers)
        assert ("Customize → MCP → Installed" in html_text) is bool(servers)
        if servers:
            assert "search for `demo-server`, and turn it on" in md_text
            assert "search for <code>demo-server</code>, and turn it on" in html_text
            assert "10. Start a new chat." in md_text
        else:
            assert "9. Start a new chat." in md_text


def test_package_only_guides_include_platform_token_setup(package, tmp_path):
    summary = build(
        package,
        targets=["copilot-cli-win", "copilot-cli-linux", "codex-win", "codex-cli-linux"],
        output_dir=tmp_path / "dist",
        archive=True,
    )
    assert summary.ok
    markdown, html, _ = write_guides(tmp_path / "dist" / "packages")
    for path in (markdown, html):
        text = path.read_text(encoding="utf-8")
        assert "MONITORING_TOKEN" in text
        assert "[Environment]::SetEnvironmentVariable" in text
        assert "export MONITORING_TOKEN=" in text
        assert "embedded credentials" in text


def test_claude_guide_for_one_platform_has_cli_and_vscode_headings(package, tmp_path):
    build(
        package,
        targets=["claude-cli-and-ide-ext-win"],
        output_dir=tmp_path / "dist",
        archive=True,
    )
    markdown, html, _ = write_guides(tmp_path / "dist" / "packages")
    lines = markdown.read_text(encoding="utf-8").splitlines()
    assert [line for line in lines if line.startswith("### ")] == [
        "### CLI",
        "### VS Code extension",
    ]
    text = html.read_text(encoding="utf-8")
    assert text.index("<h3>CLI</h3>") < text.index("<h3>VS Code extension</h3>")
    assert "<h3>Windows</h3>" not in text


def test_claude_guides_cover_the_vscode_extension(package, tmp_path):
    targets = [
        "claude-cli-and-ide-ext",
        "claude-cli-and-ide-ext-win",
        "claude-cli-and-ide-ext-linux",
    ]
    build(package, targets=targets, output_dir=tmp_path / "dist", archive=True)
    markdown, html, _ = write_guides(tmp_path / "dist" / "packages")
    readmes = [tmp_path / "dist" / "build" / target / "README.md" for target in targets]
    for path in (*readmes, markdown, html):
        text = path.read_text(encoding="utf-8")
        assert text.count("VS Code extension") == 1
        assert "/plugins" in text
        assert ".claude-plugin" in text
        assert "enter its URL here" in text
    assert "**" not in html.read_text(encoding="utf-8")


def test_earlier_claude_target_names_still_build(package, tmp_path):
    targets = ["claude-code", "claude-code-win", "claude-code-cli-linux"]
    summary = build(package, targets=targets, output_dir=tmp_path / "dist", archive=True)
    assert summary.ok
    build_root = tmp_path / "dist" / "build"
    plugin = Path("network-operations") / ".mcp.json"
    new = build(package, targets=["claude-cli-and-ide-ext"], output_dir=tmp_path / "new")
    assert new.ok
    expected = (tmp_path / "new" / "build" / "claude-cli-and-ide-ext" / plugin).read_text()
    assert "${user_config." in expected
    for target in targets:
        assert (build_root / target / plugin).read_text() == expected
    _, _, artifacts = write_guides(tmp_path / "dist" / "packages")
    assert [item.target for item in artifacts] == ["Claude Code"] * 3
