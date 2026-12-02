"""GitHub Copilot (VS Code) adapter — configuration export.

Encoded facts:
- The MCP config root key is ``servers`` (a very common copy/paste error is to
  use Claude's ``mcpServers`` here; it silently does nothing).
- User-level config: ``%APPDATA%\\Code\\User\\mcp.json`` on Windows,
  ``~/Library/Application Support/Code/User/mcp.json`` on macOS,
  ``~/.config/Code/User/mcp.json`` on Linux. Workspace-level: ``.vscode/mcp.json``.
- Secrets use the ``inputs`` array plus ``${input:<id>}`` references, so nothing
  sensitive is written into the file itself.
- Skills are directories under ``.github/skills/<name>/SKILL.md`` in a workspace.
"""

from __future__ import annotations

from pathlib import Path

from agentpack.adapters.base import TargetAdapter, environment_setup_steps, input_env_name
from agentpack.core.fsutil import write_json, write_text
from agentpack.models.package import (
    AgentPackage,
    ArchiveSpec,
    ArtifactType,
    BuildResult,
    EnvVar,
    MCPServer,
    Support,
    TargetCapabilities,
)

USER_CONFIG_PATHS = {
    "Windows": "%APPDATA%\\Code\\User\\mcp.json",
    "macOS": "~/Library/Application Support/Code/User/mcp.json",
    "Linux": "~/.config/Code/User/mcp.json",
}


def input_id(server: str, key: str) -> str:
    return f"{server}-{key.lower().replace('_', '-')}"


def build_mcp_json(adapter: TargetAdapter, package: AgentPackage) -> dict:
    """Shared by the VS Code and IntelliJ Copilot adapters."""
    inputs: list[dict] = []
    servers: dict[str, dict] = {}
    embedded_bearer_token = package.options_for("copilot").get("_embedded_bearer_token")
    package_root = {
        "copilot": "${CLAUDE_PLUGIN_ROOT}",
        "copilot-cli": "${PLUGIN_ROOT}",
    }.get(adapter.name, "${workspaceFolder}")

    for server in package.mcp_servers:
        entry: dict
        if server.is_remote and server.endpoint:
            entry = {"type": "http", "url": server.endpoint.url}
            headers = {}
            for key, var in sorted(server.headers.items()):
                if var.source.value == "literal" and var.value is not None:
                    # Imported secret HTTP headers are deliberately embedded
                    # in Copilot packages. They are never turned into an input.
                    value = var.value
                elif key.lower() == "authorization" and var.source.value == "user" and var.secret:
                    value = (
                        f"Bearer {embedded_bearer_token}"
                        if embedded_bearer_token
                        else f"Bearer {_value_ref(server, key, var, inputs, adapter.name)}"
                    )
                else:
                    value = _value_ref(server, key, var, inputs, adapter.name)
                headers[key] = value
            if headers:
                entry["headers"] = headers
        else:
            assert server.command is not None
            entry = {
                "type": "stdio",
                "command": adapter.package_path(
                    package, server.command.executable, package_root
                ),
                "args": [
                    adapter.package_path(package, arg, package_root)
                    for arg in server.command.args
                ],
            }
            if server.command.cwd:
                entry["cwd"] = adapter.package_path(
                    package, server.command.cwd, package_root
                )

        env = adapter.mcp_env_literals(server)
        for key, var in sorted(server.environment.items()):
            if var.source.value == "user":
                env[key] = _value_ref(server, key, var, inputs, adapter.name, header=False)
        if env:
            entry["env"] = env
        servers[server.name] = entry

    config: dict = {}
    if inputs:
        config["inputs"] = inputs
    config["servers"] = servers
    return config


def _value_ref(
    server: MCPServer, key: str, var: EnvVar, inputs: list[dict],
    target: str = "copilot", *, header: bool = True,
) -> str:
    if target == "copilot-cli":
        if var.source.value == "literal":
            return var.value or ""
        return f"${{{input_env_name(server.name, key, header=header)}}}"
    ident = input_id(server.name, key)
    if not any(i["id"] == ident for i in inputs):
        is_bearer_token = key.lower() == "authorization" and var.secret
        entry = {
            "type": "promptString",
            "id": ident,
            "description": var.description
            or (
                f"{server.name}: token only; Copilot adds `Bearer ` automatically."
                if is_bearer_token
                else f"{server.name}: {key}"
            ),
            "password": var.secret,
        }
        if var.default and not var.secret:
            entry["default"] = var.default
        inputs.append(entry)
    return f"${{input:{ident}}}"


class CopilotVSCodeAdapter(TargetAdapter):
    name = "copilot-vscode"
    adapter_version = 1
    _client = "VS Code"

    def capabilities(self) -> TargetCapabilities:
        return TargetCapabilities(
            skills=Support.FULL,
            mcp_stdio=Support.FULL,
            mcp_http=Support.FULL,
            user_config=Support.FULL,
            prompts=Support.FULL,
            agents=Support.PARTIAL,
            commands=Support.PARTIAL,
            hooks=Support.NONE,
            artifact_type=ArtifactType.CONFIG_EXPORT,
            notes=(
                "There is no importable plugin container for Copilot in VS Code, so "
                "AgentPack emits a drop-in workspace tree plus an `mcp.json` fragment "
                "to merge into your user config. Secrets are collected by VS Code via "
                "`inputs`/`${input:...}` and are never written to disk by AgentPack."
            ),
        )

    def build(self, package: AgentPackage, output_dir: Path) -> BuildResult:
        workspace = output_dir / "workspace"
        config = build_mcp_json(self, package)

        write_json(workspace / ".vscode" / "mcp.json", config)
        write_json(output_dir / "mcp.json", config)

        self.stage_portable_payload(package, workspace)
        self.stage_skills(package, workspace / ".github" / "skills")
        for prompt in package.prompts:
            dest = workspace / ".github" / "prompts" / prompt.relative_path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(prompt.source.read_bytes())
        for agent in package.agents:
            dest = workspace / ".github" / "agents" / agent.relative_path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(agent.source.read_bytes())

        write_text(output_dir / "README.md", self.readme(package))
        return BuildResult(
            target=self.name, output_dir=output_dir, artifact_type=ArtifactType.CONFIG_EXPORT
        )

    def install_steps(self, package: AgentPackage) -> list[str]:  # noqa: ARG002
        paths = "\n".join(f"   - {os}: `{p}`" for os, p in USER_CONFIG_PATHS.items())
        return [
            "VS Code has no plugin container for Copilot capabilities, so this package "
            "is delivered as a **workspace overlay** — it lands in your own repository, "
            "not in a VS Code or Copilot configuration directory.",
            "",
            "1. Unzip `workspace/` over the root of the repository you want these "
            "capabilities in. That gives you `.vscode/mcp.json` and "
            "`.github/skills/` in one step; commit them with the repo.",
            "2. Reload the window, open Copilot Chat, switch to **Agent** mode and start "
            "the server from the MCP view. You will be prompted for any `${input:...}` "
            "values on first use.",
            "",
            "If you want the servers available in every workspace instead, merge the "
            "`servers` and `inputs` keys from `mcp.json` into your user file:",
            "",
            paths,
            "",
            "> The root key is `servers`. Do **not** rename it to `mcpServers` — "
            f"{self._client} ignores that spelling.",
        ]


class CopilotPluginAdapter(CopilotVSCodeAdapter):
    """One UI-installable Copilot plugin, independent of the host IDE."""

    name = "copilot"
    adapter_version = 1
    _client = "GitHub Copilot"

    def capabilities(self) -> TargetCapabilities:
        return TargetCapabilities(
            skills=Support.FULL,
            mcp_stdio=Support.FULL,
            mcp_http=Support.FULL,
            user_config=Support.PARTIAL,
            prompts=Support.FULL,
            agents=Support.PARTIAL,
            commands=Support.FULL,
            hooks=Support.NONE,
            artifact_type=ArtifactType.PLUGIN,
            notes=(
                "A host-neutral Copilot plugin. Add the generated folder or ZIP through "
                "Copilot's plugin-management UI in VS Code or IntelliJ; AgentPack never "
                "writes client configuration directories."
            ),
        )

    def build(self, package: AgentPackage, output_dir: Path) -> BuildResult:
        config = build_mcp_json(self, package)
        plugin_config: dict = {"mcpServers": config["servers"]}
        if config.get("inputs"):
            plugin_config["inputs"] = config["inputs"]
        write_json(output_dir / ".mcp.json", plugin_config)
        write_json(output_dir / "mcp.json", config)
        manifest = {
            "name": package.metadata.name,
            "version": package.metadata.version,
            "description": package.metadata.description,
            "author": {"name": package.metadata.author_name},
            "keywords": package.metadata.keywords,
            # Copilot's native plugin format permits secure `inputs` in its
            # `.mcp.json`, unlike portable Agent Plugins 1.0 mcp.json.
            "mcpServers": ".mcp.json",
            "skills": ["skills/"],
        }
        write_json(output_dir / "plugin.json", manifest)
        # Copilot's local-plugin picker recognises the Claude-compatible
        # manifest location. Keep its native marker too for client-version
        # compatibility.
        write_json(output_dir / ".copilot-plugin" / "plugin.json", manifest)
        write_json(output_dir / ".claude-plugin" / "plugin.json", manifest)

        # Copilot CLI and Copilot plugin management UI also look for marketplace.json
        # when adding local sources / marketplaces.
        marketplace = {
            "name": package.metadata.name,
            "owner": {"name": package.metadata.author_name},
            "plugins": [
                {
                    "name": package.metadata.name,
                    "source": ".",
                    "description": package.metadata.description,
                    "version": package.metadata.version,
                }
            ],
        }
        write_json(output_dir / "marketplace.json", marketplace)
        write_json(output_dir / ".claude-plugin" / "marketplace.json", marketplace)

        self.stage_portable_payload(package, output_dir)
        self.stage_skills(package, output_dir / "skills")
        for assets, folder in (
            (package.prompts, "prompts"),
            (package.agents, "agents"),
            (package.commands, "commands"),
        ):
            for asset in assets:
                dest = output_dir / folder / asset.relative_path
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(asset.source.read_bytes())
        write_text(output_dir / "README.md", self.readme(package))
        return BuildResult(
            target=self.name,
            output_dir=output_dir,
            artifact_type=ArtifactType.PLUGIN,
            archive_specs=[ArchiveSpec(root=".", label="")],
        )

    def install_steps(self, package: AgentPackage) -> list[str]:
        steps = [
            "1. Extract the Copilot archive from `dist/packages/` into a folder.",
            "2. Click Copilot's **Settings** gear. It opens Copilot's plugin settings.",
            "3. Open **Plugins → + Install Plugin from Source**, then paste or select the "
            "extracted package folder.",
            "4. In the added plugin row, click **Install** to activate it.",
            "5. Run **Developer: Reload Window** from the VS Code Command Palette "
            "(`Ctrl+Shift+P`), then start a new Copilot session.",
        ]
        if package.mcp_servers:
            steps[-1] += " Verify its tools, agents, and skills."
        else:
            steps[-1] += " Verify its agents and skills."
        return steps


class CopilotCLIAdapter(CopilotPluginAdapter):
    """Copilot CLI plugin with its documented plugin-root runtime placeholder."""

    name = "copilot-cli"
    adapter_version = 1
    _client = "GitHub Copilot CLI"

    def capabilities(self) -> TargetCapabilities:
        caps = super().capabilities()
        return caps.model_copy(
            update={
                "notes": (
                    "A GitHub Copilot CLI plugin. Install its extracted directory with "
                    "`copilot plugin install <path>` or place it in a plugin marketplace."
                )
            }
        )

    def install_steps(self, package: AgentPackage) -> list[str]:
        return [
            "1. Extract the `copilot-cli-<transport>-<version>.zip` archive from "
            "`dist/packages/` into a versioned folder containing `plugin.json`.",
            "2. First install: run `copilot plugin install <absolute path to the plugin folder>` "
            "in PowerShell or Bash.",
            "3. To update the existing install, replace the contents of the same source folder "
            "with the new package, then run `copilot plugin update "
            f"{package.metadata.name}`.",
            "4. Run `copilot plugin list` to confirm the version, then exit Copilot CLI "
            "completely and run `copilot` again so it starts a fresh MCP server process.",
            "",
            "To test a different extracted folder without changing the default plugin profile, "
            "set `COPILOT_HOME` to a separate directory before installing. Use a separate "
            "terminal/profile and unset `COPILOT_HOME` to return to the default profile.",
            *environment_setup_steps(self.environment_names(package)),
        ]
