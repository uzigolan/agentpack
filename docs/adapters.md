# Target adapters

**Contents:** [Definition of supported](#definition-of-supported) ·
[claude-desktop](#claude-desktop) · [claude-cli-and-ide-ext](#claude-cli-and-ide-ext) ·
[copilot-vscode](#copilot-vscode) · [copilot-intellij](#copilot-intellij) ·
[codex](#codex) · [pi](#pi) · [universal](#universal) · [Writing an adapter](#writing-an-adapter)

## Definition of supported

A target is only `plugin` / `bundle` grade when this whole chain exists:

```text
canonical source → AgentPack → portable artifact → client-supported import
```

If the only integration is "copy this config file by hand", the artifact type is
`configuration-export`. That distinction is deliberate and is printed in the
build summary and in every generated README.

Two rules hold for every adapter:

1. **AgentPack never writes into a client's configuration directory.** It writes
   into `dist/` only; installation happens through the client's own UI or import
   command.
2. **Skills are never installed one by one.** They travel inside the target's
   package (plugin, bundle or overlay archive), so a package is installed and
   removed as one unit.

| Target | Artifact type | Import path |
|---|---|---|
| `claude-desktop` | bundle | Settings → Extensions → Install from file |
| `claude-cli-and-ide-ext` | plugin | `/plugin marketplace add` or `~/.claude/plugins/` |
| `copilot-vscode` | configuration-export | merge `mcp.json`, copy workspace tree |
| `copilot-intellij` | configuration-export (experimental) | merge `mcp.json` |
| `codex` | configuration-export | append TOML tables |
| `pi` | plugin | `pi install <folder>` |
| `universal` | archive | AgentPack itself |

---

## claude-desktop

Emits one MCPB bundle per MCP server, plus a single skills plugin.

```text
dist/build/claude-desktop/
├── mcpb/<server>/manifest.json
├── cowork-plugin/<pkg>/.claude-plugin/plugin.json
├── cowork-plugin/<pkg>/skills/<name>/
└── README.md

dist/packages/
├── claude-desktop-<server>-stdio-<version>.mcpb
├── claude-desktop-<server>-http-<hostname>-<version>.mcpb
└── claude-desktop-cowork-plugin-<version>.plugin
```

Install MCPBs through **Settings → Extensions → Install from file**. Upload the
skills `.plugin` through **Settings → Manage plugins → Add → Upload plugin**.

Key facts encoded in the adapter:

- `manifest_version` is `"0.3"`; `server.type` is `node`, `python` or `binary`,
  inferred from the executable.
- `user_config` entries are prompted at import time — this is the only target
  with a native secret prompt for MCP configuration. Values are referenced as
  `${user_config.<key>}`; `${__dirname}` resolves to the extracted bundle.
- A `.mcpb` file is a plain ZIP of the bundle directory. `agentpack package`
  produces one per server because **a bundle declares exactly one server**.
- Skills ship as one plugin package, not as folders to drop into
  `~/.claude/skills/`.
- Absolute paths in `user_config.default` are machine-specific. Do not assume a
  bundle built on one machine works on another without re-pointing them.
- On Windows, remote (`http`/`sse`) servers use AgentPack's bundled stdio-to-HTTP
  bridge. On first use it installs under `%LOCALAPPDATA%\AgentPack\bridge\`.
  The MCPB prompts for its endpoint and declared headers; it needs neither
  Node.js nor the producer repository.

## claude-cli-and-ide-ext

One package serves both the Claude Code CLI and its IDE extension. The platform
targets are `claude-cli-and-ide-ext-win` and
`claude-cli-and-ide-ext-linux`.

Emits a plugin directory plus a local marketplace manifest.

```text
dist/build/claude-cli-and-ide-ext/
├── <pkg>/.claude-plugin/plugin.json
├── <pkg>/.mcp.json          # root key: mcpServers
├── <pkg>/skills/<name>/
├── <pkg>/{commands,agents,hooks}/
└── .claude-plugin/marketplace.json
```

Claude Code packages declare `userConfig` for user-supplied values and secrets,
including imported literal secrets. MCP settings reference
`${user_config.<server>_<key>}`; secret Authorization headers add `Bearer `
automatically. After installation, run `/plugin configure <pkg>@<pkg>-marketplace`
inside Claude Code and restart it. Sensitive values use the platform's secure
credential store. A Claude Code version supporting `userConfig` is required.

Copilot IDE packages retain their `inputs` prompts. Copilot CLI packages use
environment references instead: Authorization uses `<SERVER>_TOKEN`, other
headers use `<SERVER>_<HEADER>`, and stdio environment inputs retain their names.
Codex uses `bearer_token_env_var` for Authorization and preserves other header
environment references. Generated instructions include PowerShell user-level
environment setup and Bash session exports, including all required values.
Imported literal credentials and explicit token-embedding options remain
supported for private Copilot/Codex builds; never publish those packages.

## copilot-vscode

```text
dist/build/copilot-vscode/
├── mcp.json                        # fragment for the user-level config
├── workspace/.vscode/mcp.json      # drop into a repo root
├── workspace/.github/skills/<name>/
├── workspace/.github/prompts/
└── README.md
```

- Root key is `servers`. Using Claude's `mcpServers` here fails silently — this
  is the single most common cross-client mistake.
- Secrets go through `inputs[]` with `${input:<id>}` and `password: true`, so VS
  Code prompts and stores them; AgentPack writes nothing sensitive.
- There is no plugin container, so the package is a **workspace overlay**: unzip
  `workspace/` over your own repository. It lands in your repo, never in a VS
  Code or Copilot configuration directory.
- User-level config paths (only if you want the servers everywhere):
  `%APPDATA%\Code\User\mcp.json`,
  `~/Library/Application Support/Code/User/mcp.json`, `~/.config/Code/User/mcp.json`.

## copilot

The installable Copilot package uses Copilot's plugin layout:

```text
dist/build/copilot/
├── plugin.json                    # declares `.mcp.json` and `skills/`
├── skills/<name>/SKILL.md
└── .mcp.json                       # root key: mcpServers; supports secure inputs
```

The manifest explicitly links `.mcp.json`, so VS Code discovers both skills and
MCPs when the plugin is enabled. A secret `Authorization` input asks for the
token only; the generated configuration adds `Bearer ` to the HTTP header.

In IntelliJ IDEA, open **Copilot Chat → Customizations → Plugins → Install
from Source**. Paste the `file:///` URL of the extracted folder containing
`plugin.json`. For a Windows portable stdio build, use the `copilot-win` archive
rather than `copilot-cli-win`, for example
`file:///C:/Plugins/copilot-win-stdio-0.37.1`. If you copied a Windows folder
path, replace every backslash (`\`) with a forward slash (`/`) and encode
spaces as `%20`. The same URL format applies to HTTP packages.

## copilot-intellij

Same JSON dialect, different location
(`%LOCALAPPDATA%\github-copilot\intellij\mcp.json` /
`~/.config/github-copilot/intellij/mcp.json`), no workspace-level override.
Marked **experimental**: verify skill discovery against your plugin version.

## codex

```text
dist/build/codex/
├── config.toml       # [mcp_servers.<name>] tables
├── skills/<name>/
└── README.md
```

- Configuration is **TOML**, not JSON. `type = "local"` for stdio servers.
- Environment goes in a nested `[mcp_servers.<name>.env]` table.
- Remote servers require the experimental streamable-HTTP client, and tokens are
  referenced via `bearer_token_env_var` rather than written to the file.
- Codex has no plugin or extension container. The whole target is one archive
  applied in a single step; `skills/` is extracted as a unit into
  `~/.agents/skills/`, never skill by skill.

## pi

```text
dist/build/pi/
├── package.json                  # `pi` key lists the resources below
├── extensions/mcp-servers.ts     # registers the servers in .mcp.json
├── .mcp.json                     # mcpServers + required/default inputs
├── skills/<name>/
├── prompts/ and commands/        # Pi prompt templates
└── README.md
```

- Requires Pi 0.99.0 or newer; verified against 1.12.0.
- `pi install <folder>` loads the folder in place, so it must stay where it is.
- Pi packages cannot declare MCP servers directly. The extension registers them
  with `pi.registerMcpServer()` for each session, so `/mcp` lists them but
  `pi mcp list` does not. A same-named server in the user's `mcp.json` wins.
- Pi cannot prompt for values. They are read from environment variables:
  Authorization uses `<SERVER>_TOKEN` (token only, without `Bearer`), other
  headers use `<SERVER>_<HEADER>`, and stdio inputs keep their names. Stored
  secrets are never embedded, and `--embed-token` does not apply.
- Pi expands `$NAME` and runs values that start with `!`, so literals are escaped.
- Legacy SSE servers and agents are omitted with a warning. Hooks are not supported.
- Characters Pi rejects in server names become `-`.

## universal

Loss-free interchange format: `plugin.json` index + `mcp/`, `prompts/`,
`agents/`, `commands/`, `hooks/`, `assets/` verbatim. `skills/` is the one
exception — each skill is its own `skills/<name>.zip` (that skill's
directory, zipped: `SKILL.md`, plus `references/` in bundled knowledge mode)
rather than a loose tree, so one skill can be lifted out and reused without
touching the rest of the package. No client consumes this format directly;
keep it for archival, diffing and re-packaging.

## Writing an adapter

```python
class MyClientAdapter(TargetAdapter):
    name = "my-client"

    def capabilities(self) -> TargetCapabilities:
        return TargetCapabilities(skills=Support.FULL, mcp_stdio=Support.FULL, ...)

    def validate(self, package: AgentPackage) -> Diagnostics:
        ...   # target-specific warnings, with stable codes

    def install_steps(self, package: AgentPackage) -> list[str]:
        ...   # markdown lines, reused by the README and by dist/INSTALL.md

    def build(self, package: AgentPackage, output_dir: Path) -> BuildResult:
        self.stage_skills(package, output_dir / "skills")
        write_json(output_dir / "config.json", ...)
        write_text(output_dir / "README.md", self.readme(package))
        return BuildResult(target=self.name, output_dir=output_dir,
                           artifact_type=ArtifactType.CONFIG_EXPORT)
```

Archive naming is handled by the builder:
`<package>-<target>-<version>.zip` for the whole target directory, or
`<package>-<target>-<label>-<version><suffix>` for each `ArchiveSpec` an adapter
returns. Every artifact therefore names its target and version.

Before writing one, answer the research checklist in
[compatibility.md](compatibility.md) and record the answers there.
