"""Pi coding agent adapter — a local Pi package.

Encoded facts (verified against Pi 1.12.0):
- A Pi package is a directory whose ``package.json`` lists its resources under
  the ``pi`` key. ``pi install <path>`` loads it in place, without copying.
- Packages carry skills, prompt templates and extensions, but have no MCP
  manifest field. Servers are added with ``pi.registerMcpServer()``, so the
  package ships a small extension that registers the servers in ``.mcp.json``.
- Pi resolves ``env`` and ``headers`` values: ``${NAME}`` is an environment
  variable and a leading ``!`` *runs a shell command*. Literals are escaped.
- Pi has no secret prompt, and rejects the legacy SSE transport.
"""

from __future__ import annotations

import re
from pathlib import Path

from agentpack.adapters.base import TargetAdapter, environment_setup_steps, input_env_name
from agentpack.core.diagnostics import AP1003, AP2201, AP2401, AgentPackError, Diagnostics
from agentpack.core.fsutil import write_json, write_text
from agentpack.models.package import (
    AgentPackage,
    ArchiveSpec,
    ArtifactType,
    BuildResult,
    EnvVar,
    FileAsset,
    MCPServer,
    Support,
    TargetCapabilities,
    TransportType,
)

MINIMUM_PI_VERSION = "0.99.0"
PACKAGE_ROOT = "${PACKAGE_ROOT}"

MCP_EXTENSION = """\
// Registers the MCP servers declared in ../.mcp.json for each Pi session.
import { readFileSync } from "node:fs";
import { dirname } from "node:path";
import { fileURLToPath } from "node:url";

const root = dirname(dirname(fileURLToPath(import.meta.url)));

const atRoot = (value) => value.replaceAll("${PACKAGE_ROOT}", () => root);

// Pi expands `$` and runs values starting with `!`; a default is plain text.
const literal = (value) => value.replaceAll("$", "$$$$").replace(/^!/, "$!");

// Pi refuses to connect when a referenced variable is unset, so apply defaults
// and leave out optional values here. Missing required values are left for Pi to report.
function withInputs(values, inputs) {
  const result = {};
  for (const [key, value] of Object.entries(values)) {
    const name = /\\$\\{([A-Za-z_][A-Za-z0-9_]*)\\}$/.exec(value)?.[1];
    const input = name && inputs[name];
    if (!input || process.env[name]) result[key] = value;
    else if (input.default !== undefined) result[key] = literal(input.default);
    else if (input.required) result[key] = value;
  }
  return result;
}

export default function (pi) {
  if (typeof pi.registerMcpServer !== "function") {
    throw new Error("This package needs Pi MINIMUM_PI_VERSION or newer for its MCP servers.");
  }
  const { mcpServers, inputs = {} } = JSON.parse(readFileSync(`${root}/.mcp.json`, "utf8"));
  const problems = [];
  for (const [name, server] of Object.entries(mcpServers)) {
    const config = { ...server };
    if (config.command) config.command = atRoot(config.command);
    if (config.args) config.args = config.args.map(atRoot);
    if (config.cwd) config.cwd = atRoot(config.cwd);
    if (config.env) config.env = withInputs(config.env, inputs[name] ?? {});
    if (config.headers) config.headers = withInputs(config.headers, inputs[name] ?? {});
    try {
      pi.registerMcpServer(name, config);
    } catch (error) {
      problems.push(`MCP server "${name}": ${error.message}`);
    }
  }
  if (problems.length > 0) {
    pi.on("session_start", (_event, ctx) => ctx.ui.notify(problems.join("\\n"), "error"));
  }
}
""".replace("MINIMUM_PI_VERSION", MINIMUM_PI_VERSION)


def escape_literal(value: str) -> str:
    """Keep Pi from expanding ``$NAME`` or executing a leading ``!``."""
    escaped = value.replace("$", "$$")
    return f"${escaped}" if escaped.startswith("!") else escaped


def server_name(name: str) -> str:
    """Pi accepts only letters, digits, ``_`` and ``-`` in server names."""
    return re.sub(r"[^A-Za-z0-9_-]", "-", name)


def npm_name(name: str) -> str:
    return name.lower().strip("._")


def is_reference(var: EnvVar) -> bool:
    """Values read from the user's environment; stored secrets are never embedded."""
    return var.source.value == "user" or var.secret


def supported_servers(package: AgentPackage) -> list[MCPServer]:
    return [s for s in package.mcp_servers if s.transport is not TransportType.SSE]


class PiAdapter(TargetAdapter):
    name = "pi"
    adapter_version = 1

    def capabilities(self) -> TargetCapabilities:
        return TargetCapabilities(
            skills=Support.FULL,
            mcp_stdio=Support.FULL,
            mcp_http=Support.FULL,
            user_config=Support.NONE,
            prompts=Support.FULL,
            agents=Support.NONE,
            commands=Support.PARTIAL,
            hooks=Support.NONE,
            artifact_type=ArtifactType.PLUGIN,
            spec_version="1.12.0",
            last_verified="2026-12-26",
            notes=(
                f"Requires Pi {MINIMUM_PI_VERSION} or newer. A bundled extension registers the "
                "MCP servers for each session, so they appear in `/mcp` but not in "
                "`pi mcp list`. A server of the same name in the user's `mcp.json` takes "
                "precedence. Legacy SSE servers are not supported. Commands become prompt "
                "templates; Claude-specific command syntax is not translated."
            ),
        )

    def validate(self, package: AgentPackage) -> Diagnostics:
        diags = Diagnostics()
        policy = package.compatibility_policy.value
        report = {"error": diags.error, "ignore": diags.info}.get(policy, diags.warning)
        for server in package.mcp_servers:
            if server.transport is TransportType.SSE:
                report(
                    AP2201,
                    f"'{server.name}' was omitted: Pi does not support legacy SSE; "
                    "use the server's streamable HTTP endpoint",
                    target=self.name,
                )
        if package.agents:
            report(AP2401, f"{len(package.agents)} agent(s) were omitted", target=self.name)
        seen: dict[str, str] = {}
        for server in supported_servers(package):
            # Pi treats names that differ only in `-` and `_` as the same server.
            key = server_name(server.name).replace("-", "_")
            if key in seen:
                diags.error(
                    AP1003,
                    f"'{seen[key]}' and '{server.name}' are the same server name in Pi",
                    target=self.name,
                )
            seen[key] = server.name
        return diags

    def user_input_rows(self, package: AgentPackage) -> list[tuple[str, str, EnvVar]]:
        return [
            (server.name, key, var)
            for server in supported_servers(package)
            for key, var in sorted({**server.environment, **server.headers}.items())
            if is_reference(var)
        ]

    def environment_names(self, package: AgentPackage) -> list[str]:
        return [
            input_env_name(server.name, key, header=header)
            for server in supported_servers(package)
            for header, values in ((False, server.environment), (True, server.headers))
            for key, var in values.items()
            if is_reference(var)
        ]

    def _values(self, server: MCPServer, *, header: bool) -> tuple[dict, dict]:
        """Return Pi config values and the inputs they read from the environment."""
        values: dict[str, str] = {}
        inputs: dict[str, dict] = {}
        for key, var in sorted((server.headers if header else server.environment).items()):
            if not is_reference(var):
                if var.value is not None:
                    values[key] = escape_literal(var.value)
                continue
            name = input_env_name(server.name, key, header=header)
            bearer = header and var.secret and key.lower() == "authorization"
            values[key] = f"Bearer ${{{name}}}" if bearer else f"${{{name}}}"
            inputs[name] = {"required": var.required}
            if var.default and not var.secret:
                inputs[name]["default"] = var.default
        return values, inputs

    def _server_entry(self, package: AgentPackage, server: MCPServer) -> tuple[dict, dict]:
        headers, header_inputs = self._values(server, header=True)
        env, env_inputs = self._values(server, header=False)
        entry: dict = {}
        if server.is_remote:
            if not server.endpoint:
                raise AgentPackError(AP1003, f"mcp server '{server.name}' has no endpoint")
            entry = {"type": "http", "url": server.endpoint.url}
            if headers:
                entry["headers"] = headers
        else:
            assert server.command is not None
            entry = {
                "type": "stdio",
                "command": self.package_path(package, server.command.executable, PACKAGE_ROOT),
                "args": [
                    self.package_path(package, arg, PACKAGE_ROOT) for arg in server.command.args
                ],
            }
            if server.command.cwd:
                entry["cwd"] = self.package_path(package, server.command.cwd, PACKAGE_ROOT)
            if env:
                entry["env"] = env
        if server.description:
            entry["description"] = server.description
        return entry, header_inputs if server.is_remote else env_inputs

    def _stage_templates(self, assets: list[FileAsset], folder: str, root: Path) -> list[str]:
        """Copy Markdown templates; Pi names each command after its file."""
        paths = []
        for asset in assets:
            relative = Path(asset.relative_path)
            if relative.suffix.lower() != ".md":
                continue
            # VS Code's `review.prompt.md` would otherwise become `/review.prompt`.
            relative = relative.with_name(relative.name.replace(".prompt.md", ".md"))
            dest = root / folder / relative
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(asset.source.read_bytes())
            paths.append(f"./{folder}/{relative.as_posix()}")
        return sorted(set(paths))

    def build(self, package: AgentPackage, output_dir: Path) -> BuildResult:
        meta = package.metadata
        # The payload goes first so it cannot replace the package's own manifest.
        self.stage_portable_payload(package, output_dir)

        resources: dict[str, list[str]] = {}
        servers = supported_servers(package)
        if servers:
            config: dict[str, dict] = {"mcpServers": {}}
            inputs = {}
            for server in servers:
                name = server_name(server.name)
                config["mcpServers"][name], server_inputs = self._server_entry(package, server)
                if server_inputs:
                    inputs[name] = server_inputs
            if inputs:
                config["inputs"] = inputs
            write_json(output_dir / ".mcp.json", config)
            write_text(output_dir / "extensions" / "mcp-servers.ts", MCP_EXTENSION)
            resources["extensions"] = ["./extensions/mcp-servers.ts"]
        if package.skills:
            self.stage_skills(package, output_dir / "skills")
            resources["skills"] = ["./skills"]
        templates = self._stage_templates(
            [p for p in package.prompts if p.kind == "prompt"], "prompts", output_dir
        ) + self._stage_templates(package.commands, "commands", output_dir)
        if templates:
            resources["prompts"] = templates

        manifest: dict = {
            "name": npm_name(meta.name),
            "version": meta.version,
            "description": meta.description or f"{meta.title} skills and MCP tools.",
            "keywords": list(dict.fromkeys(["pi-package", *meta.keywords])),
        }
        if meta.authors:
            manifest["author"] = meta.author_name
        for key in ("homepage", "repository", "license"):
            if value := getattr(meta, key):
                manifest[key] = value
        manifest["pi"] = resources
        write_json(output_dir / "package.json", manifest)
        write_text(output_dir / "README.md", self.readme(package))
        return BuildResult(
            target=self.name,
            output_dir=output_dir,
            artifact_type=ArtifactType.PLUGIN,
            archive_specs=[ArchiveSpec(root=".", label="", arc_root=meta.name)],
        )

    def install_steps(self, package: AgentPackage, shell: str | None = None) -> list[str]:
        steps = [
            "Extract the package to a permanent folder (the one containing `package.json`). "
            "Pi loads it from there without copying, so do not move or delete it afterwards.",
            "",
            f"```{shell or 'bash'}",
            'pi install "<absolute path to the extracted folder>"',
            "pi list",
            "```",
            "",
            "To update, replace the contents of that same folder and restart Pi. To uninstall, "
            'run `pi remove "<absolute path to the extracted folder>"`.',
            "",
            "To try the package for one session without installing it, run "
            '`pi -e "<absolute path to the extracted folder>"`.',
        ]
        if supported_servers(package):
            steps += [
                "",
                "Inside Pi, run `/mcp` to check the MCP servers. They are registered by the "
                "package, so `pi mcp list` does not show them.",
            ]
        return steps + environment_setup_steps(self.environment_names(package), shell)
