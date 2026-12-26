from __future__ import annotations

import json
import zipfile
from pathlib import Path

from agentpack.core.builder import build
from agentpack.core.diagnostics import AP1002, Diagnostics
from agentpack.core.loader import load_package
from agentpack.models.package import (
    BuildOptions,
    EnvVar,
    EnvVarSource,
    FileAsset,
    KnowledgeMode,
    PortablePayload,
)


def _skill_zip_names(zip_path: Path) -> set[str]:
    with zipfile.ZipFile(zip_path) as zf:
        return {name for name in zf.namelist() if not name.endswith("/")}


def _skill_zip_text(zip_path: Path, member: str) -> str:
    with zipfile.ZipFile(zip_path) as zf:
        return zf.read(member).decode("utf-8")

ALL_TARGETS = [
    "universal",
    "claude-desktop",
    "claude-cli-and-ide-ext",
    "copilot",
    "codex",
]


def _build(package, tmp_path: Path, **kw):
    return build(package, targets=ALL_TARGETS, output_dir=tmp_path / "dist", **kw)


def test_builds_every_target(package, tmp_path: Path):
    summary = _build(package, tmp_path)
    assert summary.ok
    assert {r.target for r in summary.results} == set(ALL_TARGETS)
    manifest = json.loads(summary.manifest_path.read_text(encoding="utf-8"))
    assert manifest["packageVersion"] == "0.1.0"
    assert len(manifest["artifacts"]) == len(ALL_TARGETS)


def test_build_is_deterministic(package, tmp_path: Path):
    first = _build(package, tmp_path / "a")
    second = _build(package, tmp_path / "b")
    digests = {
        (a["target"], a["sha256"]) for a in json.loads(first.manifest_path.read_text())["artifacts"]
    }
    other = {
        (a["target"], a["sha256"])
        for a in json.loads(second.manifest_path.read_text())["artifacts"]
    }
    assert digests == other


def test_copilot_plugin_has_a_manifest_and_mcp_config(package, tmp_path: Path):
    _build(package, tmp_path)
    config = json.loads(
        (tmp_path / "dist" / "build" / "copilot" / "mcp.json").read_text(encoding="utf-8")
    )
    assert "servers" in config and "mcpServers" not in config
    ids = {i["id"] for i in config["inputs"]}
    assert "netops-netops-token" in ids
    assert config["servers"]["netops"]["env"]["NETOPS_TOKEN"] == "${input:netops-netops-token}"
    assert config["servers"]["netops"]["env"]["NETOPS_READONLY"] == "true"
    assert (
        config["servers"]["monitoring"]["headers"]["Authorization"]
        == "Bearer ${input:monitoring-authorization}"
    )
    assert all(i["password"] is not None for i in config["inputs"])
    root_plugin = json.loads((tmp_path / "dist" / "build" / "copilot" / "plugin.json").read_text())
    assert root_plugin["mcpServers"] == ".mcp.json"
    assert root_plugin["skills"] == ["skills/"]
    plugin = tmp_path / "dist" / "build" / "copilot" / ".copilot-plugin" / "plugin.json"
    assert json.loads(plugin.read_text(encoding="utf-8"))["name"] == "network-operations"
    assert (plugin.parents[1] / ".claude-plugin" / "plugin.json").is_file()
    plugin_mcp = json.loads((plugin.parents[1] / ".mcp.json").read_text(encoding="utf-8"))
    assert "mcpServers" in plugin_mcp


def test_copilot_cli_plugin_uses_the_cli_plugin_root(package, tmp_path: Path):
    payload = tmp_path / "payload"
    (payload / "runtime").mkdir(parents=True)
    (payload / "runtime" / "server.exe").write_bytes(b"runtime")
    package.portable_payload = PortablePayload(source_dir=payload)
    stdio_server = next(server for server in package.mcp_servers if not server.is_remote)
    assert stdio_server.command is not None
    stdio_server.command.executable = "${packageRoot}/runtime/server.exe"
    summary = build(package, targets=["copilot-cli"], output_dir=tmp_path / "dist")
    assert summary.ok
    output = tmp_path / "dist" / "build" / "copilot-cli"
    manifest = json.loads((output / "plugin.json").read_text(encoding="utf-8"))
    assert manifest["mcpServers"] == ".mcp.json"
    mcp = json.loads((output / ".mcp.json").read_text(encoding="utf-8"))
    assert mcp["mcpServers"]["netops"]["command"].startswith("${PLUGIN_ROOT}/")
    marketplace = json.loads((output / "marketplace.json").read_text(encoding="utf-8"))
    assert marketplace["name"] == "network-operations"
    assert marketplace["plugins"][0]["name"] == "network-operations"
    assert marketplace["plugins"][0]["source"] == "."
    assert (output / ".claude-plugin" / "marketplace.json").is_file()


def test_copilot_cli_win_archive_is_flat(package, tmp_path: Path):
    # Windows' own "Extract All" already wraps a zip in a folder; the
    # archive itself must not double up on that.
    build(package, targets=["copilot-cli-win"], output_dir=tmp_path / "dist", archive=True)
    archive = next((tmp_path / "dist" / "packages").glob("copilot-cli-win-*.zip"))
    with zipfile.ZipFile(archive) as contents:
        assert "plugin.json" in contents.namelist()
        assert "network-operations/plugin.json" not in contents.namelist()


def test_copilot_archive_is_flat(package, tmp_path: Path):
    build(package, targets=["copilot"], output_dir=tmp_path / "dist", archive=True)
    archive = next((tmp_path / "dist" / "packages").glob("copilot-*.zip"))
    with zipfile.ZipFile(archive) as contents:
        assert "plugin.json" in contents.namelist()
        assert "network-operations/plugin.json" not in contents.namelist()


def test_archive_without_mcp_omits_transport_label(package, tmp_path: Path):
    package.mcp_servers = []
    package.skills = []
    package.metadata.description = "A sample package containing custom agents."
    agent_source = tmp_path / "sample.agent.md"
    agent_source.write_text(
        "---\nname: sample\ndescription: sample agent.\n---\n", encoding="utf-8"
    )
    package.agents = [
        FileAsset(
            name="sample",
            kind="agent",
            source=agent_source,
            relative_path="sample.agent.md",
        )
    ]
    summary = build(package, targets=["copilot"], output_dir=tmp_path / "dist", archive=True)

    assert summary.ok
    assert all(diagnostic.code != AP1002 for diagnostic in summary.diagnostics.warnings)
    assert (tmp_path / "dist" / "packages" / "copilot-agent-0.1.0.zip").is_file()
    assert (tmp_path / "dist" / "packages" / "INSTALL-agent-0.1.0.md").is_file()
    install_guide = (tmp_path / "dist" / "INSTALL.md").read_text(encoding="utf-8")
    assert "- 1 agent(s): sample" in install_guide
    assert "MCP" not in install_guide
    assert "copilot-<transport>" not in install_guide


def test_copilot_cli_linux_archive_extracts_into_one_package_directory(package, tmp_path: Path):
    # `unzip` on Linux has no default wrapping folder, so the archive must
    # supply its own.
    build(package, targets=["copilot-cli-linux"], output_dir=tmp_path / "dist", archive=True)
    archive = next((tmp_path / "dist" / "packages").glob("copilot-cli-linux-*.zip"))
    with zipfile.ZipFile(archive) as contents:
        assert "network-operations/plugin.json" in contents.namelist()
        assert "plugin.json" not in contents.namelist()


def test_no_secret_value_leaks_into_any_artifact(package, tmp_path: Path):
    package.mcp_servers[1].environment["NETOPS_TOKEN"].description = "token"
    _build(package, tmp_path)
    for path in (tmp_path / "dist").rglob("*"):
        if path.is_file() and path.suffix in {".json", ".toml", ".md", ".yaml"}:
            assert "supersecret" not in path.read_text(encoding="utf-8", errors="ignore")


def test_copilot_can_embed_a_runtime_bearer_token(package, tmp_path: Path):
    package.target_options["copilot"] = {"_embedded_bearer_token": "pack-time-token"}
    _build(package, tmp_path)
    config = json.loads((tmp_path / "dist" / "build" / "copilot" / "mcp.json").read_text())
    assert config["servers"]["monitoring"]["headers"]["Authorization"] == "Bearer pack-time-token"
    assert "monitoring-authorization" not in {item["id"] for item in config["inputs"]}


def test_imported_http_token_is_embedded_only_for_copilot_and_codex(package, tmp_path: Path):
    token = "Bearer imported-test-token"
    authorization = package.mcp_servers[0].headers["Authorization"]
    authorization.source = EnvVarSource.LITERAL
    authorization.value = token

    _build(package, tmp_path)

    copilot = json.loads((tmp_path / "dist" / "build" / "copilot" / ".mcp.json").read_text())
    assert copilot["mcpServers"]["monitoring"]["headers"]["Authorization"] == token
    assert "monitoring-authorization" not in {
        item["id"] for item in copilot.get("inputs", [])
    }

    codex = json.loads(
        (tmp_path / "dist" / "build" / "codex" / "plugins" / "network-operations" / ".mcp.json")
        .read_text()
    )
    assert codex["mcpServers"]["monitoring"]["headers"]["Authorization"] == token
    assert "bearer_token_env_var" not in codex["mcpServers"]["monitoring"]

    claude = json.loads(
        (tmp_path / "dist" / "build" / "claude-desktop" / "mcpb" / "monitoring" / "manifest.json")
        .read_text()
    )
    assert token not in json.dumps(claude)
    assert "Authorization: Bearer ${user_config.authorization}" in claude["server"]["mcp_config"][
        "args"
    ]

    for target in ("claude-cli-and-ide-ext", "universal"):
        for path in (tmp_path / "dist" / "build" / target).rglob("*"):
            if path.is_file() and path.suffix in {".json", ".yaml", ".md"}:
                assert token not in path.read_text(encoding="utf-8", errors="ignore")


def test_universal_reveal_secrets_is_opt_in(package, tmp_path: Path):
    # A full "Bearer ..." literal is left untouched; a bare token gets the
    # scheme added, matching how every other adapter expects a secret
    # Authorization value to be stored.
    full_header = "Bearer imported-test-token"
    authorization = package.mcp_servers[0].headers["Authorization"]
    authorization.source = EnvVarSource.LITERAL
    authorization.value = full_header

    mcp_json = tmp_path / "dist" / "build" / "universal" / "mcp.json"

    _build(package, tmp_path)
    assert not mcp_json.exists()

    package.target_options.setdefault("universal", {})["_reveal_secrets"] = True
    _build(package, tmp_path)
    raw = json.loads(mcp_json.read_text(encoding="utf-8"))
    assert raw["monitoring"] == {
        "type": "http",
        "url": "https://mcp.example.com/mcp",
        "headers": {"Authorization": full_header},
    }
    assert raw["netops"]["type"] == "stdio"

    authorization.value = "bare-market-token"
    _build(package, tmp_path)
    raw = json.loads(mcp_json.read_text(encoding="utf-8"))
    assert raw["monitoring"]["headers"]["Authorization"] == "Bearer bare-market-token"


def test_claude_desktop_manifest_shape(package, tmp_path: Path):
    _build(package, tmp_path)
    bundle = (
        tmp_path / "dist" / "build" / "claude-desktop" / "mcpb" / "netops" / "manifest.json"
    )
    manifest = json.loads(bundle.read_text(encoding="utf-8"))
    assert manifest["manifest_version"] == "0.3"
    assert manifest["name"] == "a84574dbcb"  # sha256("network-operations:netops")[:10]
    assert manifest["server"]["type"] == "python"
    assert manifest["server"]["entry_point"] == "netops_mcp.server"
    assert manifest["server"]["mcp_config"]["env"]["NETOPS_TOKEN"] == "${user_config.netops_token}"
    assert manifest["user_config"]["netops_token"]["sensitive"] is True
    assert "default" not in manifest["user_config"]["netops_token"]


def test_claude_desktop_ships_skills_as_one_plugin(package, tmp_path: Path):
    _build(package, tmp_path)
    plugin = (
        tmp_path / "dist" / "build" / "claude-desktop" / "cowork-plugin" / "network-operations"
    )
    assert (plugin / ".claude-plugin" / "plugin.json").is_file()
    assert (plugin / "skills" / "network-analysis" / "SKILL.md").is_file()
    assert (plugin / "skills" / "incident-report" / "SKILL.md").is_file()
    # No loose skills tree to copy by hand.
    assert not (tmp_path / "dist" / "build" / "claude-desktop" / "skills").exists()


def test_claude_desktop_plugin_normalizes_dotted_package_name(package, tmp_path: Path):
    package.metadata.name = "remote-http-0341-hub.ai.rnd.rad.com"
    package.mcp_servers = []
    summary = build(
        package, targets=["claude-desktop"], output_dir=tmp_path / "dist", archive=True
    )
    assert summary.ok
    archive = next((tmp_path / "dist" / "packages").glob("*.plugin"))
    manifest = json.loads(_skill_zip_text(archive, ".claude-plugin/plugin.json"))
    assert manifest["name"] == "remote-http-0341-hub-ai-rnd-rad-com"
    assert "skills/network-analysis/SKILL.md" in _skill_zip_names(archive)


def test_claude_desktop_bundles_windows_http_bridge(package, tmp_path: Path):
    _build(package, tmp_path)
    manifest = json.loads(
        (
            tmp_path / "dist" / "build" / "claude-desktop" / "mcpb" / "monitoring" / "manifest.json"
        ).read_text(encoding="utf-8")
    )
    config = manifest["server"]["mcp_config"]
    assert manifest["server"]["type"] == "binary"
    assert config["command"] == "${__dirname}/server/agentpack-http-bridge-setup.exe"
    assert config["args"][:2] == ["--url", "https://mcp.example.com/mcp"]
    assert "--header" in config["args"]
    assert "Authorization: Bearer ${user_config.authorization}" in config["args"]
    assert manifest["user_config"]["authorization"]["sensitive"] is True
    assert manifest["user_config"]["authorization"]["title"] == "Bearer token"
    manifest_path = (
        tmp_path / "dist" / "build" / "claude-desktop" / "mcpb" / "monitoring"
        / "server" / "agentpack-http-bridge-setup.exe"
    )
    assert manifest_path.is_file()
    assert manifest_path.stat().st_size > 0


def test_claude_code_uses_mcpservers_key(package, tmp_path: Path):
    _build(package, tmp_path)
    config = json.loads(
        (
            tmp_path / "dist" / "build" / "claude-cli-and-ide-ext"
            / "network-operations" / ".mcp.json"
        ).read_text(encoding="utf-8")
    )
    assert "mcpServers" in config
    assert config["monitoring"]["url"] if "monitoring" in config else True
    assert config["mcpServers"]["monitoring"]["url"] == "https://mcp.example.com/mcp"


def test_claude_user_config_prompts_for_stored_secrets_on_both_platforms(package, tmp_path):
    remote = next(server for server in package.mcp_servers if server.is_remote)
    remote.headers["Authorization"].source = EnvVarSource.LITERAL
    remote.headers["Authorization"].value = "Bearer private-test-token"
    remote.headers["X-Market-Token"] = EnvVar(secret=True, value="private-market-token")
    targets = ["claude-cli-and-ide-ext-win", "claude-cli-and-ide-ext-linux"]
    build(package, targets=targets, output_dir=tmp_path / "dist")
    for target in targets:
        root = tmp_path / "dist" / "build" / target
        plugin = root / package.metadata.name
        manifest = json.loads((plugin / ".claude-plugin" / "plugin.json").read_text())
        config = json.loads((plugin / ".mcp.json").read_text())
        options = manifest["userConfig"]
        assert options["monitoring_authorization"]["sensitive"] is True
        assert "default" not in options["monitoring_authorization"]
        assert options["netops_netops_token"]["sensitive"] is True
        headers = config["mcpServers"]["monitoring"]["headers"]
        assert headers["Authorization"] == "Bearer ${user_config.monitoring_authorization}"
        assert headers["X-Market-Token"] == "${user_config.monitoring_x_market_token}"
        assert config["mcpServers"]["netops"]["env"]["NETOPS_TOKEN"] == (
            "${user_config.netops_netops_token}"
        )
        assert "/plugin configure network-operations@network-operations-marketplace" in (
            root / "README.md"
        ).read_text()
        assert "private-test-token" not in (plugin / ".mcp.json").read_text()


def test_cli_user_inputs_use_environment_and_platform_token_instructions(package, tmp_path):
    remote = next(server for server in package.mcp_servers if server.is_remote)
    remote.headers["X-Market-Token"] = EnvVar(secret=True)
    targets = ["copilot-cli-win", "copilot-cli-linux", "codex-win", "codex-cli-linux"]
    build(package, targets=targets, output_dir=tmp_path / "dist")
    for target in targets:
        root = tmp_path / "dist" / "build" / target
        readme = (root / "README.md").read_text()
        assert "MONITORING_X_MARKET_TOKEN" in readme
        assert "MONITORING_TOKEN" in readme
        if target.endswith("linux"):
            assert "export MONITORING_TOKEN=" in readme
            assert "[Environment]::SetEnvironmentVariable" not in readme
        else:
            assert "[Environment]::SetEnvironmentVariable('MONITORING_TOKEN'" in readme
        plugin = root if target.startswith("copilot") else root / "plugins" / package.metadata.name
        config = json.loads((plugin / ".mcp.json").read_text())
        headers = config["mcpServers"]["monitoring"]["headers"]
        if target.startswith("copilot"):
            assert headers["Authorization"] == "Bearer ${MONITORING_TOKEN}"
            assert "inputs" not in config
        assert headers["X-Market-Token"] == "${MONITORING_X_MARKET_TOKEN}"
    remote.headers["X-Market-Token"].source = EnvVarSource.LITERAL
    remote.headers["X-Market-Token"].value = "private-market-token"
    build(package, targets=["codex-win"], output_dir=tmp_path / "literal")
    plugin = tmp_path / "literal" / "build" / "codex-win" / "plugins" / package.metadata.name
    config = json.loads((plugin / ".mcp.json").read_text())
    assert config["mcpServers"]["monitoring"]["headers"]["X-Market-Token"] == (
        "${MONITORING_X_MARKET_TOKEN}"
    )
    assert "private-market-token" not in (plugin / ".mcp.json").read_text()
    assert "MONITORING_X_MARKET_TOKEN" in (plugin / "README.md").read_text()


def test_claude_user_config_defaults_and_normalized_key_collisions(package, tmp_path):
    remote = next(server for server in package.mcp_servers if server.is_remote)
    remote.headers["X-Retry-Count"] = EnvVar(type="number", default="3")
    remote.headers["X-Enabled"] = EnvVar(type="boolean", default="false")
    summary = build(package, targets=["claude-cli-and-ide-ext"], output_dir=tmp_path / "valid")
    assert summary.ok
    manifest = json.loads(
        (tmp_path / "valid" / "build" / "claude-cli-and-ide-ext" / package.metadata.name
         / ".claude-plugin" / "plugin.json").read_text()
    )
    assert manifest["userConfig"]["monitoring_x_retry_count"]["default"] == 3
    assert manifest["userConfig"]["monitoring_x_enabled"]["default"] is False
    remote.headers["X_Retry_Count"] = EnvVar(secret=True)
    summary = build(package, targets=["claude-cli-and-ide-ext"], output_dir=tmp_path / "invalid")
    assert not summary.ok
    assert any("duplicate Claude userConfig key" in d.message for d in summary.diagnostics)


def test_claude_code_plugin_root_is_a_local_marketplace(package, tmp_path: Path):
    build(
        package,
        targets=["claude-cli-and-ide-ext-linux"],
        output_dir=tmp_path / "dist",
        archive=True,
    )
    marketplace = json.loads(
        (
            tmp_path
            / "dist"
            / "build"
            / "claude-cli-and-ide-ext-linux"
            / "network-operations"
            / ".claude-plugin"
            / "marketplace.json"
        ).read_text(encoding="utf-8")
    )
    assert marketplace["plugins"][0]["source"] == "."
    archives = list(
        (tmp_path / "dist" / "packages").glob("claude-cli-and-ide-ext-linux-*.zip")
    )
    assert len(archives) == 1
    with zipfile.ZipFile(archives[0]) as archive:
        assert "network-operations/.claude-plugin/marketplace.json" in archive.namelist()
        assert ".claude-plugin/marketplace.json" not in archive.namelist()


def test_claude_linux_readme_has_cli_install_and_reconnect_steps(package, tmp_path: Path):
    build(package, targets=["claude-cli-and-ide-ext-linux"], output_dir=tmp_path / "dist")
    readme = (
        tmp_path / "dist" / "build" / "claude-cli-and-ide-ext-linux" / "README.md"
    ).read_text(encoding="utf-8")
    assert "claude plugin marketplace add" in readme
    assert "claude plugin install" in readme
    assert "claude plugin marketplace update network-operations-marketplace" in readme
    assert "claude plugin update network-operations@network-operations-marketplace" in readme
    assert 'claude --plugin-dir "<path to the extracted plugin folder>"' in readme
    assert "claude mcp list" in readme
    assert "Start a new session after updating" in readme
    assert "chmod +x" not in readme


def test_cli_platform_readmes_explain_how_to_replace_old_plugins(package, tmp_path: Path):
    targets = [
        "claude-cli-and-ide-ext-win",
        "copilot-cli-win",
        "copilot-cli-linux",
        "codex-win",
        "codex-cli-linux",
    ]
    build(package, targets=targets, output_dir=tmp_path / "dist")
    readmes = {
        target: (tmp_path / "dist" / "build" / target / "README.md").read_text(encoding="utf-8")
        for target in targets
    }
    assert (
        "claude plugin marketplace update network-operations-marketplace"
        in readmes["claude-cli-and-ide-ext-win"]
    )
    assert (
        "claude plugin update network-operations@network-operations-marketplace"
        in readmes["claude-cli-and-ide-ext-win"]
    )
    assert "$env:COPILOT_HOME" in readmes["copilot-cli-win"]
    assert "export COPILOT_HOME" in readmes["copilot-cli-linux"]
    assert "copilot plugin update network-operations" in readmes["copilot-cli-win"]
    assert "copilot plugin update network-operations" in readmes["copilot-cli-linux"]
    assert "PowerShell" in readmes["copilot-cli-win"]
    assert "Bash" in readmes["copilot-cli-linux"]
    assert "codex plugin remove <old-plugin>@<old-marketplace>" in readmes["codex-win"]
    assert "codex plugin remove <old-plugin>@<old-marketplace>" in readmes["codex-cli-linux"]


def test_codex_emits_installable_plugin(package, tmp_path: Path):
    _build(package, tmp_path)
    plugin_dir = tmp_path / "dist" / "build" / "codex" / "plugins" / "network-operations"
    manifest = json.loads(
        (plugin_dir / ".codex-plugin" / "plugin.json").read_text(encoding="utf-8")
    )
    assert manifest["name"] == "network-operations"
    assert manifest["skills"] == "./skills/"
    assert manifest["mcpServers"] == "./.mcp.json"
    mcp = json.loads((plugin_dir / ".mcp.json").read_text(encoding="utf-8"))
    assert mcp["mcpServers"]["netops"]["type"] == "stdio"
    marketplace = json.loads(
        (
            tmp_path / "dist" / "build" / "codex" / ".agents" / "plugins" / "marketplace.json"
        ).read_text(encoding="utf-8")
    )
    assert marketplace["plugins"][0]["source"]["path"] == "./plugins/network-operations"


def test_codex_win_archive_is_flat(package, tmp_path: Path):
    # Windows' own "Extract All" already wraps a zip in a folder; the
    # archive itself must not double up on that.
    build(package, targets=["codex-win"], output_dir=tmp_path / "dist", archive=True)
    archive = next((tmp_path / "dist" / "packages").glob("codex-win-marketplace-*.zip"))
    with zipfile.ZipFile(archive) as contents:
        assert ".agents/plugins/marketplace.json" in contents.namelist()
        assert "network-operations/.agents/plugins/marketplace.json" not in contents.namelist()


def test_codex_linux_archive_extracts_into_one_package_directory(package, tmp_path: Path):
    # `unzip` on Linux has no default wrapping folder, so the archive must
    # supply its own.
    build(package, targets=["codex-cli-linux"], output_dir=tmp_path / "dist", archive=True)
    archive = next((tmp_path / "dist" / "packages").glob("codex-cli-linux-marketplace-*.zip"))
    with zipfile.ZipFile(archive) as contents:
        assert "network-operations/.agents/plugins/marketplace.json" in contents.namelist()
        assert ".agents/plugins/marketplace.json" not in contents.namelist()


def test_universal_linux_archive_extracts_into_one_package_directory(package, tmp_path: Path):
    # universal has no archive_specs of its own (it isn't a single-root
    # bundle like the plugin adapters), so the platform wrapper must inject
    # arc_root itself when targeting linux.
    build(package, targets=["universal-linux"], output_dir=tmp_path / "dist", archive=True)
    archive = next((tmp_path / "dist" / "packages").glob("universal-linux-*.zip"))
    with zipfile.ZipFile(archive) as contents:
        assert "network-operations/plugin.json" in contents.namelist()
        assert "plugin.json" not in contents.namelist()


def test_universal_win_archive_is_flat(package, tmp_path: Path):
    build(package, targets=["universal-win"], output_dir=tmp_path / "dist", archive=True)
    archive = next((tmp_path / "dist" / "packages").glob("universal-win-*.zip"))
    with zipfile.ZipFile(archive) as contents:
        assert "plugin.json" in contents.namelist()
        assert "network-operations/plugin.json" not in contents.namelist()


def test_linux_platform_target_uses_linux_runtime_path(package, tmp_path: Path):
    payload = tmp_path / "payload"
    runtime = payload / "runtime" / "linux-x86_64" / "rad-mcp-runtime"
    runtime.parent.mkdir(parents=True)
    runtime.write_bytes(b"runtime")
    runtime.chmod(0o755)
    package.portable_payload = PortablePayload(source_dir=payload)
    stdio_server = next(server for server in package.mcp_servers if not server.is_remote)
    assert stdio_server.command is not None
    stdio_server.command.executable = (
        "${packageRoot}/runtime/windows-amd64/rad-mcp-runtime.exe"
    )
    build(
        package,
        targets=["codex-cli-linux"],
        output_dir=tmp_path / "dist",
        archive=True,
    )
    config = json.loads(
        (
            tmp_path
            / "dist"
            / "build"
            / "codex-cli-linux"
            / "plugins"
            / "network-operations"
            / ".mcp.json"
        ).read_text(encoding="utf-8")
    )
    executable = config["mcpServers"]["netops"]["command"]
    assert "runtime/linux-x86_64/" in executable
    assert not executable.endswith(".exe")
    archive = next((tmp_path / "dist" / "packages").glob("codex-cli-linux-*.zip"))
    with zipfile.ZipFile(archive) as zf:
        runtime_info = zf.getinfo(
            "network-operations/plugins/network-operations/runtime/linux-x86_64/"
            "rad-mcp-runtime"
        )
    assert runtime_info.external_attr >> 16 & 0o111


def test_codex_uses_an_environment_variable_for_remote_bearer_tokens(package, tmp_path: Path):
    build(package, targets=["codex"], output_dir=tmp_path / "dist")
    mcp = json.loads(
        (tmp_path / "dist" / "build" / "codex" / "plugins" / "network-operations" / ".mcp.json")
        .read_text(encoding="utf-8")
    )
    remote = mcp["mcpServers"]["monitoring"]
    assert remote["bearer_token_env_var"] == "MONITORING_TOKEN"
    assert "headers" not in remote


def test_codex_can_embed_a_runtime_bearer_token(package, tmp_path: Path):
    package.target_options["codex"] = {"_embedded_bearer_token": "pack-time-token"}
    build(package, targets=["codex"], output_dir=tmp_path / "dist")
    mcp = json.loads(
        (tmp_path / "dist" / "build" / "codex" / "plugins" / "network-operations" / ".mcp.json")
        .read_text(encoding="utf-8")
    )
    remote = mcp["mcpServers"]["monitoring"]
    assert remote["headers"]["Authorization"] == "Bearer pack-time-token"
    assert remote["url"] == "https://mcp.example.com/mcp"
    assert remote["type"] == "http"
    assert "bearer_token_env_var" not in remote


def test_served_mode_strips_references_and_stamps(package, tmp_path: Path):
    package.build.knowledge = KnowledgeMode.SERVED
    _build(package, tmp_path)
    skill_zip = tmp_path / "dist" / "build" / "universal" / "skills" / "network-analysis.zip"
    names = _skill_zip_names(skill_zip)
    assert not any(name.startswith("references/") for name in names)
    assert "<!--agentpack-mode:served-->" in _skill_zip_text(skill_zip, "SKILL.md")


def test_bundled_mode_keeps_references(package, tmp_path: Path):
    _build(package, tmp_path)
    skill_zip = tmp_path / "dist" / "build" / "universal" / "skills" / "network-analysis.zip"
    assert "references/alarms.md" in _skill_zip_names(skill_zip)
    assert "<!--agentpack-mode:served-->" not in _skill_zip_text(skill_zip, "SKILL.md")


def test_served_is_the_default_when_the_manifest_says_nothing(package, tmp_path: Path):
    package.build = BuildOptions()
    assert package.build.knowledge is KnowledgeMode.SERVED
    _build(package, tmp_path)
    skill_zip = tmp_path / "dist" / "build" / "universal" / "skills" / "network-analysis.zip"
    assert not any(name.startswith("references/") for name in _skill_zip_names(skill_zip))


def test_builds_zipped_skill_as_a_normal_skill_folder(project: Path, tmp_path: Path):
    archive = project / "skills" / "zipped-skill.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("zipped-skill/SKILL.md", "---\nname: zipped-skill\ndescription: zip\n---\n")
        zf.writestr("zipped-skill/references/reference.md", "source")
    from agentpack.core.diagnostics import Diagnostics
    from agentpack.core.loader import load_package

    package = load_package(project, Diagnostics())
    package.build.knowledge = KnowledgeMode.BUNDLED
    summary = build(package, targets=["universal"], output_dir=tmp_path / "dist")
    assert summary.ok
    skill_zip = tmp_path / "dist" / "build" / "universal" / "skills" / "zipped-skill.zip"
    assert "SKILL.md" in _skill_zip_names(skill_zip)
    assert _skill_zip_text(skill_zip, "references/reference.md") == "source"


def test_strict_mode_fails_on_warnings(package, tmp_path: Path):
    summary = _build(package, tmp_path, strict=True)
    assert summary.diagnostics.warnings
    assert not summary.results


def test_every_archive_names_package_target_and_version(package, tmp_path: Path):
    summary = _build(package, tmp_path, archive=True)
    for result in summary.results:
        assert result.archives, f"{result.target} produced no archive"
        for path in result.archives:
            assert path.name.startswith(f"{result.target}-")
            assert path.stem.endswith("0.1.0")


def test_claude_desktop_archives_are_split_per_server_plus_skills(package, tmp_path: Path):
    summary = _build(package, tmp_path, archive=True)
    claude = next(r for r in summary.results if r.target == "claude-desktop")
    assert sorted(p.name for p in claude.archives) == [
        "claude-desktop-cowork-plugin-mixed-0.1.0.plugin",
        "claude-desktop-monitoring-http-mcp.example.com-0.1.0.mcpb",
        "claude-desktop-netops-stdio-0.1.0.mcpb",
    ]


def test_archive_name_describes_single_transport(project, tmp_path: Path):
    http_package = load_package(project, Diagnostics())
    http_server = next(server for server in http_package.mcp_servers if server.is_remote)
    assert http_server.endpoint is not None
    http_server.endpoint.url = "http://172.18.178.24/mcp"
    http_package.mcp_servers = [http_server]
    http_package.metadata.version = "0.27.0"
    http_summary = build(
        http_package, targets=["copilot"], output_dir=tmp_path / "http" / "dist", archive=True
    )
    assert [path.name for path in http_summary.results[0].archives] == [
        "copilot-http-172.18.178.24-0.27.0.zip"
    ]

    stdio_package = load_package(project, Diagnostics())
    stdio_package.mcp_servers = [
        server for server in stdio_package.mcp_servers if not server.is_remote
    ]
    stdio_package.metadata.version = "0.27.0"
    stdio_summary = build(
        stdio_package,
        targets=["copilot"],
        output_dir=tmp_path / "stdio" / "dist",
        archive=True,
    )
    assert [path.name for path in stdio_summary.results[0].archives] == [
        "copilot-stdio-0.27.0.zip"
    ]
    for transport in ("http", "stdio"):
        dist = tmp_path / transport / "dist"
        paths = [
            dist / "INSTALL.md",
            dist / "build" / "copilot" / "README.md",
            *sorted((dist / "packages").glob("INSTALL-*")),
        ]
        assert len(paths) == 4
        for path in paths:
            text = path.read_text(encoding="utf-8")
            assert "Chat: Install Plugin from Source" in text
            assert "Do not add the folder as a marketplace" in text


def test_packaging_clears_archives_from_the_previous_run(package, tmp_path: Path):
    output = tmp_path / "dist"
    stale = output / "packages" / "old-package.zip"
    stale.parent.mkdir(parents=True)
    stale.write_text("stale", encoding="utf-8")

    summary = build(package, targets=["universal"], output_dir=output, archive=True)

    assert summary.ok
    assert not stale.exists()
    assert sorted(path.name for path in (output / "packages").iterdir()) == [
        "INSTALL-mixed-0.1.0.html",
        "INSTALL-mixed-0.1.0.md",
        "universal-mixed-0.1.0.zip",
    ]


def test_partial_target_build_preserves_other_target_packages(package, tmp_path: Path):
    output = tmp_path / "dist"
    # First build universal archive
    build(package, targets=["universal"], output_dir=output, archive=True)
    universal_archive = output / "packages" / "universal-mixed-0.1.0.zip"
    assert universal_archive.exists()

    # Next build a specific copilot-cli-win target archive
    build(package, targets=["copilot-cli-win"], output_dir=output, archive=True)
    copilot_archive = output / "packages" / "copilot-cli-win-mixed-0.1.0.zip"
    assert copilot_archive.exists()
    # The universal archive from the other target must be preserved
    assert universal_archive.exists()
    manifest = json.loads((output / "agentpack-build.json").read_text(encoding="utf-8"))
    assert manifest["targets"] == ["universal", "copilot-cli-win"]
    assert [item["target"] for item in manifest["artifacts"]] == [
        "universal", "copilot-cli-win"
    ]


def test_partial_build_reports_invalid_manifest_without_overwriting_it(package, tmp_path: Path):
    output = tmp_path / "dist"
    output.mkdir()
    manifest = output / "agentpack-build.json"
    manifest.write_text("{invalid", encoding="utf-8")

    summary = build(package, targets=["universal"], output_dir=output)

    assert not summary.ok
    assert "Cannot read existing build manifest" in summary.diagnostics.errors[0].message
    assert manifest.read_text(encoding="utf-8") == "{invalid"


def test_readmes_forbid_manual_copying(package, tmp_path: Path):
    summary = _build(package, tmp_path)
    for result in summary.results:
        readme = (result.output_dir / "README.md").read_text(encoding="utf-8")
        assert "skills are never installed one by one" in readme


def test_every_target_emits_a_readme(package, tmp_path: Path):
    summary = _build(package, tmp_path)
    for result in summary.results:
        assert (result.output_dir / "README.md").is_file()


def test_payload_files_beyond_the_windows_path_limit_are_packaged(package, tmp_path: Path):
    payload = tmp_path / "payload"
    name = "/".join(["runtime", "a" * 40, "b" * 40, "manual.md"])
    source = payload / name
    source.parent.mkdir(parents=True)
    source.write_text("manual", encoding="utf-8")
    package.portable_payload = PortablePayload(source_dir=payload)
    # The payload itself is within the limit; only the output location exceeds it.
    output = tmp_path / ("o" * max(1, 170 - len(str(tmp_path))))
    summary = build(
        package, targets=["claude-cli-and-ide-ext"], output_dir=output, archive=True
    )
    assert summary.ok
    result = summary.results[0]
    built = result.output_dir / package.metadata.name / name
    assert len(str(built.resolve())) > 260
    assert f"{package.metadata.name}/{name}" in result.files
    with zipfile.ZipFile(result.archives[0]) as archive:
        assert archive.read(f"{package.metadata.name}/{package.metadata.name}/{name}") == b"manual"
