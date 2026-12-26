from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from agentpack.adapters.pi import escape_literal
from agentpack.core.builder import build
from agentpack.core.package_docs import write_guides
from agentpack.models.package import (
    EnvVar,
    EnvVarSource,
    FileAsset,
    PortablePayload,
    TransportType,
    UnsupportedFeaturePolicy,
)


def _build(package, tmp_path: Path, target: str = "pi", **kw) -> Path:
    summary = build(package, targets=[target], output_dir=tmp_path / "dist", **kw)
    assert summary.ok, [d.render() for d in summary.diagnostics]
    return tmp_path / "dist" / "build" / target


def _json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _server(package, *, remote: bool):
    return next(s for s in package.mcp_servers if s.is_remote is remote)


def test_emits_an_installable_pi_package(package, tmp_path: Path):
    root = _build(package, tmp_path)
    manifest = _json(root / "package.json")
    assert manifest["name"] == "network-operations"
    assert manifest["version"] == "0.1.0"
    assert "pi-package" in manifest["keywords"]
    assert manifest["pi"] == {
        "extensions": ["./extensions/mcp-servers.ts"],
        "skills": ["./skills"],
    }
    assert (root / "extensions" / "mcp-servers.ts").is_file()
    assert (root / "skills" / "network-analysis" / "SKILL.md").is_file()


def test_mcp_values_reference_the_environment(package, tmp_path: Path):
    config = _json(_build(package, tmp_path) / ".mcp.json")
    remote = config["mcpServers"]["monitoring"]
    assert remote["type"] == "http"
    assert remote["url"] == "https://mcp.example.com/mcp"
    assert remote["headers"] == {"Authorization": "Bearer ${MONITORING_TOKEN}"}
    assert config["mcpServers"]["netops"]["env"] == {
        "NETOPS_INVENTORY": "${NETOPS_INVENTORY}",
        "NETOPS_READONLY": "true",
        "NETOPS_TOKEN": "${NETOPS_TOKEN}",
    }
    assert config["inputs"]["netops"]["NETOPS_TOKEN"] == {"required": True}


def test_stored_secrets_are_never_embedded(package, tmp_path: Path):
    stored = EnvVar(source=EnvVarSource.LITERAL, secret=True, value="private-value")
    _server(package, remote=True).headers["Authorization"] = stored
    _server(package, remote=False).environment["API_KEY"] = stored
    root = _build(package, tmp_path)
    for path in root.rglob("*"):
        if path.is_file():
            assert b"private-value" not in path.read_bytes()
    readme = (root / "README.md").read_text(encoding="utf-8")
    assert "MONITORING_TOKEN" in readme
    assert "API_KEY" in readme


@pytest.mark.parametrize(
    ("value", "escaped"),
    [("plain", "plain"), ("a$HOME", "a$$HOME"), ("!whoami", "$!whoami"), ("$!x", "$$!x")],
)
def test_literals_cannot_expand_or_run_commands(value: str, escaped: str):
    assert escape_literal(value) == escaped


def test_sse_and_agents_are_reported_and_omitted(package, tmp_path: Path):
    _server(package, remote=True).transport = TransportType.SSE
    source = tmp_path / "helper.md"
    source.write_text("helper", encoding="utf-8")
    package.agents = [
        FileAsset(name="helper", kind="agent", source=source, relative_path="helper.md")
    ]
    summary = build(package, targets=["pi"], output_dir=tmp_path / "dist")
    assert summary.ok
    assert {d.code for d in summary.diagnostics.warnings} == {"AP2201", "AP2401"}
    config = _json(tmp_path / "dist" / "build" / "pi" / ".mcp.json")
    assert set(config["mcpServers"]) == {"netops"}

    package.compatibility_policy = UnsupportedFeaturePolicy.ERROR
    assert not build(package, targets=["pi"], output_dir=tmp_path / "strict").ok


def test_server_names_that_collide_in_pi_are_rejected(package, tmp_path: Path):
    package.mcp_servers[0].name = "my.server"
    package.mcp_servers[1].name = "my_server"
    assert not build(package, targets=["pi"], output_dir=tmp_path / "dist").ok


def test_prompts_and_commands_become_templates(package, tmp_path: Path):
    source = tmp_path / "source.md"
    source.write_text("Review $ARGUMENTS", encoding="utf-8")
    package.prompts = [
        FileAsset(name="r", kind="prompt", source=source, relative_path="review.prompt.md"),
        FileAsset(name="i", kind="instruction", source=source, relative_path="style.md"),
    ]
    package.commands = [
        FileAsset(name="d", kind="command", source=source, relative_path="ops/deploy.md")
    ]
    root = _build(package, tmp_path)
    templates = _json(root / "package.json")["pi"]["prompts"]
    assert templates == ["./prompts/review.md", "./commands/ops/deploy.md"]
    assert all((root / path).is_file() for path in templates)


def test_skills_only_package_has_no_extension(package, tmp_path: Path):
    package.mcp_servers = []
    root = _build(package, tmp_path)
    assert _json(root / "package.json")["pi"] == {"skills": ["./skills"]}
    assert not (root / ".mcp.json").exists()


def test_portable_payload_uses_the_package_root_and_keeps_the_manifest(package, tmp_path: Path):
    payload = tmp_path / "payload"
    runtime = payload / "runtime" / "linux-x86_64" / "server"
    runtime.parent.mkdir(parents=True)
    runtime.write_bytes(b"runtime")
    (payload / "package.json").write_text('{"name": "payload"}', encoding="utf-8")
    package.portable_payload = PortablePayload(source_dir=payload)
    command = _server(package, remote=False).command
    command.executable = "${packageRoot}/runtime/windows-amd64/server.exe"
    root = _build(package, tmp_path, "pi-linux", archive=True)
    entry = _json(root / ".mcp.json")["mcpServers"]["netops"]
    assert entry["command"] == "${PACKAGE_ROOT}/runtime/linux-x86_64/server"
    assert _json(root / "package.json")["name"] == "network-operations"
    archive = next((tmp_path / "dist" / "packages").glob("pi-linux-*.zip"))
    with zipfile.ZipFile(archive) as zf:
        info = zf.getinfo("network-operations/runtime/linux-x86_64/server")
        assert info.external_attr >> 16 & 0o111


def test_guides_cover_both_platforms(package, tmp_path: Path):
    build(package, targets=["pi-win", "pi-linux"], output_dir=tmp_path / "dist", archive=True)
    readme = tmp_path / "dist" / "build"
    windows = (readme / "pi-win" / "README.md").read_text(encoding="utf-8")
    linux = (readme / "pi-linux" / "README.md").read_text(encoding="utf-8")
    assert "SetEnvironmentVariable('MONITORING_TOKEN'" in windows
    assert "export MONITORING_TOKEN=" not in windows
    assert "export MONITORING_TOKEN=" in linux
    markdown, html, artifacts = write_guides(tmp_path / "dist" / "packages")
    assert [a.target for a in artifacts] == ["Pi", "Pi"]
    for path in (markdown, html):
        text = path.read_text(encoding="utf-8")
        assert "pi install" in text
        assert "MONITORING_TOKEN" in text
