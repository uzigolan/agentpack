"""Claude Code adapter — plugin directory with a marketplace entry.

Encoded facts:
- A plugin is a directory containing ``.claude-plugin/plugin.json``.
- Skills live in ``skills/<name>/SKILL.md``; commands in ``commands/``;
  agents in ``agents/``; hooks in ``hooks/``.
- MCP servers are declared in ``.mcp.json`` using the ``mcpServers`` root key
  (note: *not* ``servers`` — that is the VS Code Copilot spelling).
- ``.claude-plugin/marketplace.json`` lets the directory be added as a local
  marketplace with ``/plugin marketplace add <path>``.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from agentpack.adapters.base import TargetAdapter
from agentpack.adapters.client_setup import client_setup_text
from agentpack.core.diagnostics import AP1001, AgentPackError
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


def user_config_key(server: str, key: str) -> str:
    ident = re.sub(r"[^A-Za-z0-9_]", "_", f"{server}_{key}").lower()
    return f"input_{ident}" if ident[0].isdigit() else ident


def vscode_steps(plugin: str | None) -> list[str]:
    """Numbered Markdown steps for the Claude Code VS Code extension."""
    name = f"`{plugin}`" if plugin else "the plugin"
    return [
        f"1. {client_setup_text('claude-vscode')}",
        "2. Extract the ZIP to a permanent folder. Do not move or delete it afterwards.",
        "3. In the Claude Code chat box in VS Code, type `/plugins` (with an **s**) "
        "to open **Manage Plugins**.",
        "4. On the **Marketplaces** tab, paste the full path of the extracted folder into the "
        "**GitHub repo, URL, or path…** field and click **Add**. "
        "Use the folder that contains `.claude-plugin`. If your team hosts this package as a "
        "marketplace, enter its URL here instead of extracting the ZIP.",
        "5. Adding the marketplace does not install the plugin. On the **Plugins** tab, "
        f"search for {name}, click **Install** next to it under **Available**, then choose "
        "**Install for you** to use it in all your projects.",
        "6. If a form asks for values, fill it in. For Authorization, enter only the token, "
        "without `Bearer`. To change values later, use **Configure options** (the gear icon) "
        "on the plugin's row.",
        "7. Start a new chat. If the skills or MCP tools are missing, run "
        "**Developer: Reload Window** from the Command Palette.",
        "8. To update, replace the files in the same folder and click the refresh icon on the "
        "**Marketplaces** tab. If the old version remains, uninstall the plugin and install "
        "it again.",
    ]


def vscode_section(plugin: str | None) -> list[str]:
    return [
        "",
        "### VS Code extension",
        "",
        "The Claude Code CLI is not required. If you already installed the plugin with the CLI "
        "at user scope on this computer, the extension has it too; skip these steps.",
        "",
        *vscode_steps(plugin),
    ]


def configuration_steps(package: AgentPackage) -> list[str]:
    if not any(
        var.source.value == "user" or var.secret
        for server in package.mcp_servers
        for var in [*server.environment.values(), *server.headers.values()]
    ):
        return []
    name = package.metadata.name
    return [
        "",
        "Open Claude Code after installation and configure the plugin:",
        "",
        "```text",
        f"/plugin configure {name}@{name}-marketplace",
        "```",
        "For Authorization, enter only the token, without `Bearer`. Sensitive values use "
        "the platform's secure credential store, not the plugin files. Restart Claude Code "
        "after configuring. This requires a Claude Code version supporting `userConfig`.",
    ]


def mcp_server_entry(
    adapter: TargetAdapter,
    server: MCPServer,
    package: AgentPackage | None = None,
    package_root: str = "${CLAUDE_PLUGIN_ROOT}",
) -> dict:
    """`mcpServers` value in Claude's JSON dialect."""
    def value_ref(key: str, var: EnvVar) -> str:
        if adapter.name == "claude-cli-and-ide-ext" and (var.source.value == "user" or var.secret):
            value = f"${{user_config.{user_config_key(server.name, key)}}}"
            if key.lower() == "authorization" and var.secret:
                return f"Bearer {value}"
            return value
        return adapter.placeholder(key, var)

    env = adapter.mcp_env_literals(server)
    env.update({k: value_ref(k, v) for k, v in sorted(server.environment.items())
                if v.source.value == "user"
                or (adapter.name == "claude-cli-and-ide-ext" and v.secret)})
    if server.is_remote and server.endpoint:
        entry: dict = {"type": server.transport.value, "url": server.endpoint.url}
        headers = {
            k: value_ref(k, v) for k, v in sorted(server.headers.items())
        }
        if headers:
            entry["headers"] = headers
        return entry

    assert server.command is not None
    resolve = (
        (lambda value: adapter.package_path(package, value, package_root))
        if package is not None
        else (lambda value: value)
    )
    entry = {
        "type": "stdio",
        "command": resolve(server.command.executable),
        "args": [resolve(arg) for arg in server.command.args],
    }
    if server.command.cwd:
        entry["cwd"] = resolve(server.command.cwd)
    if env:
        entry["env"] = env
    return entry


class ClaudeCodeAdapter(TargetAdapter):
    name = "claude-cli-and-ide-ext"
    adapter_version = 1

    def user_input_rows(self, package: AgentPackage) -> list[tuple[str, str, EnvVar]]:
        return [
            (server.name, key, var)
            for server in package.mcp_servers
            for key, var in sorted({**server.environment, **server.headers}.items())
            if var.source.value == "user" or var.secret
        ]

    def capabilities(self) -> TargetCapabilities:
        return TargetCapabilities(
            skills=Support.FULL,
            mcp_stdio=Support.FULL,
            mcp_http=Support.FULL,
            user_config=Support.FULL,
            prompts=Support.FULL,
            agents=Support.FULL,
            commands=Support.FULL,
            hooks=Support.FULL,
            artifact_type=ArtifactType.PLUGIN,
            notes=(
                "Claude Code prompts for userConfig values. Sensitive values are stored "
                "in the platform's secure credential store. Requires a client supporting "
                "the userConfig manifest field."
            ),
        )

    def build(self, package: AgentPackage, output_dir: Path) -> BuildResult:
        meta = package.metadata
        plugin_dir = output_dir / meta.name

        plugin_json = {
            "name": meta.name,
            "description": meta.description,
            "version": meta.version,
        }
        user_config = {}
        declared: dict[str, tuple[str, str]] = {}
        for server in package.mcp_servers:
            for key, var in [*server.environment.items(), *server.headers.items()]:
                if var.source.value != "user" and not var.secret:
                    continue
                ident = user_config_key(server.name, key)
                if ident in declared and declared[ident] != (server.name, key):
                    raise AgentPackError(AP1001, f"duplicate Claude userConfig key: {ident}")
                declared[ident] = (server.name, key)
                option = {
                    "type": var.type,
                    "title": var.title or key,
                    "description": var.description or f"{server.name}: value for {key}",
                    "required": var.required,
                    "sensitive": var.secret,
                }
                if var.default is not None and not var.secret:
                    if var.type in {"number", "boolean"}:
                        try:
                            default = json.loads(var.default)
                        except ValueError as exc:
                            raise AgentPackError(AP1001, f"invalid default for {ident}") from exc
                        valid = (
                            type(default) is bool if var.type == "boolean"
                            else type(default) in (int, float)
                        )
                        if not valid:
                            raise AgentPackError(AP1001, f"invalid {var.type} default for {ident}")
                        option["default"] = default
                    else:
                        option["default"] = var.default
                user_config[ident] = option
        if user_config:
            plugin_json["userConfig"] = user_config
        if meta.authors:
            plugin_json["author"] = {"name": meta.author_name}
        if meta.homepage:
            plugin_json["homepage"] = meta.homepage
        if meta.repository:
            plugin_json["repository"] = meta.repository
        if meta.license:
            plugin_json["license"] = meta.license
        if meta.keywords:
            plugin_json["keywords"] = meta.keywords
        write_json(plugin_dir / ".claude-plugin" / "plugin.json", plugin_json)

        if package.mcp_servers:
            write_json(
                plugin_dir / ".mcp.json",
                {"mcpServers": {
                    s.name: mcp_server_entry(self, s, package) for s in package.mcp_servers
                }},
            )

        self.stage_portable_payload(package, plugin_dir)
        self.stage_skills(package, plugin_dir / "skills")
        for assets, folder in (
            (package.commands, "commands"),
            (package.agents, "agents"),
            (package.hooks, "hooks"),
        ):
            for asset in assets:
                dest = plugin_dir / folder / asset.relative_path
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(asset.source.read_bytes())

        for asset in package.assets:
            dest = plugin_dir / "assets" / asset.relative_path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(asset.source.read_bytes())

        marketplace = {
            "name": f"{meta.name}-marketplace",
            "description": meta.description,
            "owner": {"name": meta.author_name},
            "plugins": [
                {
                    "name": meta.name,
                    "source": f"./{meta.name}",
                    "description": meta.description,
                    "version": meta.version,
                }
            ],
        }
        write_json(output_dir / ".claude-plugin" / "marketplace.json", marketplace)
        write_json(
            plugin_dir / ".claude-plugin" / "marketplace.json",
            {**marketplace, "plugins": [{**marketplace["plugins"][0], "source": "."}]},
        )

        write_text(output_dir / "README.md", self.readme(package))
        return BuildResult(
            target=self.name,
            output_dir=output_dir,
            artifact_type=ArtifactType.PLUGIN,
            archive_specs=[ArchiveSpec(root=".", label="", arc_root=meta.name)],
        )

    def install_steps(self, package: AgentPackage) -> list[str]:
        return [
            "Add this directory as a local marketplace, then install the plugin. "
            "The plugin carries the MCP servers and every skill, so nothing is copied "
            "into `~/.claude/` by hand:",
            "",
            "```bash",
            "/plugin marketplace add <absolute path to this directory>",
            f"/plugin install {package.metadata.name}@{package.metadata.name}-marketplace",
            "```",
            *configuration_steps(package),
            *vscode_section(package.metadata.name),
        ]


# Re-exported for adapters that share Claude's JSON dialect.
__all__ = ["ClaudeCodeAdapter", "mcp_server_entry"]
