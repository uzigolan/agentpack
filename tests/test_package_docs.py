from __future__ import annotations

import json
import re
import zipfile
from pathlib import Path

import pytest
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
    assert "claude --plugin-dir" in markdown
    assert "## Claude Code (CLI and IDE extension)" in markdown
    assert "## VS Code GitHub Copilot extension" in markdown
    _, copilot_sections = markdown.split("\n## GitHub Copilot CLI\n", 1)
    cli_steps, app_and_later = copilot_sections.split("\n## GitHub Copilot App (UI)\n", 1)
    app_steps = app_and_later.split("\n## ", 1)[0]
    assert "install the GitHub Copilot CLI" in cli_steps
    assert "copilot plugin install" in cli_steps
    assert "copilot plugin update demo-cli" in cli_steps
    assert "$env:COPILOT_HOME" in cli_steps
    assert 'export COPILOT_HOME="$HOME/.copilot-plugin-test"' in cli_steps
    assert "exit Copilot CLI completely" in cli_steps
    assert "1. **If it is not installed yet, install the GitHub Copilot App.**" in app_steps
    assert "search for `demo-cli` and check that it stays on" in app_steps
    assert "install the GitHub Copilot CLI" not in app_steps
    assert "copilot plugin " not in app_steps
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
    assert html.count("ghapp://plugins/install?source=demo-cli%40demo-cli") == 1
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


def test_copilot_ide_guides_list_http_and_stdio_archives(tmp_path: Path):
    packages = tmp_path / "packages"
    packages.mkdir()
    archives = [
        "copilot-win-stdio-0.37.1.zip",
        "copilot-win-http-127.0.0.1-0.37.1.zip",
    ]
    cli_archive = "copilot-cli-win-stdio-0.37.1.zip"
    for name in (*archives, cli_archive):
        _zip(packages / name, "plugin.json", {"name": "demo"})

    markdown, html, _ = write_guides(packages)
    md_text = markdown.read_text(encoding="utf-8")
    html_text = html.read_text(encoding="utf-8")
    heading = "IntelliJ IDEA GitHub Copilot extension"
    md_vscode, md_intellij = md_text.split("\n## VS Code GitHub Copilot extension\n", 1)[1].split(
        f"\n## {heading}\n", 1
    )
    md_intellij = md_intellij.split("\n## ", 1)[0]
    html_vscode = html_text.split("<h2>VS Code GitHub Copilot extension</h2>", 1)[1].split(
        "</section>", 1
    )[0]
    html_intellij = html_text.split(f"<h2>{heading}</h2>", 1)[1].split("</section>", 1)[0]
    for section in (md_vscode, html_vscode):
        assert all(name in section for name in archives)
        assert "Chat: Install Plugin from Source" in section
        assert "Do not add the folder as a marketplace" in section
        assert "Developer: Reload Window" in section
    for section in (md_intellij, html_intellij):
        assert all(name in section for name in archives)
        assert cli_archive not in section
        assert "Copilot Chat → Customizations → Plugins → Install from Source" in section
        assert "file:///C:/Plugins/copilot-win-stdio-0.37.1" in section
        assert "%20" in section
    assert r"replace every backslash (`\`) with a forward slash (`/`)" in md_intellij
    assert r"replace every backslash (<code>\</code>) with a forward slash" in html_intellij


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
            assert "11. Start a new chat." in md_text
        else:
            assert "10. Start a new chat." in md_text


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


ALL_TARGETS = {
    "windows": [
        "claude-desktop-win", "claude-cli-and-ide-ext-win", "copilot-win", "copilot-cli-win",
        "codex-win", "pi-win",
    ],
    "linux": ["claude-cli-and-ide-ext-linux", "copilot-cli-linux", "codex-cli-linux", "pi-linux"],
}
CLI_INSTALLERS = {
    "windows": [
        "claude.ai/install.ps1", "winget install GitHub.Copilot",
        "chatgpt.com/codex/install.ps1", "pi.dev/install.ps1",
    ],
    "linux": [
        "claude.ai/install.sh", "gh.io/copilot-install", "chatgpt.com/codex/install.sh",
        "pi.dev/install.sh",
    ],
}
FIRST = "If it is not installed yet, install"


def _numbers(lines: list[str]) -> list[int]:
    return [int(m[1]) for line in lines if (m := re.match(r"(\d+)\. ", line))]


@pytest.mark.parametrize("platform", ["windows", "linux"])
@pytest.mark.parametrize("transport", ["http", "stdio"])
def test_every_client_section_starts_with_installing_the_client(
    package, tmp_path, platform, transport
):
    package.mcp_servers = [s for s in package.mcp_servers if s.transport.value == transport]
    assert package.mcp_servers
    output = tmp_path / "dist"
    summary = build(package, targets=ALL_TARGETS[platform], output_dir=output, archive=True)
    assert summary.ok
    markdown, html, _ = write_guides(output / "packages")
    text = markdown.read_text(encoding="utf-8")
    page = html.read_text(encoding="utf-8")

    sections = 0
    for section in re.split(r"^#{2,3} ", text, flags=re.M)[1:]:
        lines = section.splitlines()
        numbers = _numbers(lines)
        if not numbers or lines[0] == "Verify":
            continue
        sections += 1
        first = next(line for line in lines if line.startswith("1. "))
        assert FIRST in first, lines[0]
        assert numbers == list(range(1, len(numbers) + 1)), lines[0]
    lists = re.findall(r"<ol>(<li>.*?</li>)", page, flags=re.S)
    assert sum(FIRST in item for item in lists) == sections == len(lists) - 1

    other = "linux" if platform == "windows" else "windows"
    for command in CLI_INSTALLERS[platform]:
        assert text.count(command) == 1 and page.count(command) == 1
    assert not any(command in text + page for command in CLI_INSTALLERS[other])

    for target in ALL_TARGETS[platform]:
        readme = (output / "build" / target / "README.md").read_text(encoding="utf-8")
        install = readme.split("## Install", 1)[1].lstrip().split("\n\n", 1)[1]
        assert re.match(r"(1\. |\*\*Step 1\.\*\* )\*\*" + FIRST, install), target


def test_universal_archive_has_no_client_step(package, tmp_path):
    output = tmp_path / "dist"
    build(package, targets=["universal"], output_dir=output)
    readme = output / "build" / "universal" / "README.md"
    assert FIRST not in readme.read_text(encoding="utf-8")
