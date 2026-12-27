# Changelog

All notable changes to this project are documented here.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

The canonical manifest schema (`apiVersion`) is versioned independently of the
CLI; see [docs/manifest.md](docs/manifest.md).

## [Unreleased]

### Fixed

- The generated Markdown install guide puts the GitHub Copilot App and CLI in
  separate sections, so the CLI setup does not appear to be an app prerequisite.

## [0.2.0] - 2026-12-27

### Fixed

- Files whose full path exceeds the 260-character Windows limit during a build
  are no longer left out of packages silently.
- Building only some targets keeps the other targets in `agentpack-build.json`,
  and platform targets are recorded under their full name, such as
  `copilot-cli-win`. An unreadable build manifest is now reported instead of
  being overwritten.
- The GitHub Copilot App guide installs through a link opened with Win+R, because
  the app's own switch may not save for a local marketplace, and adds the step
  that turns on the MCP server.
- The VS Code GitHub Copilot guide uses **Chat: Install Plugin from Source**.

### Added

- `pi` target (plus `pi-win` and `pi-linux`) for the Pi coding agent. It builds
  a local Pi package with skills, prompt templates and MCP servers, installed
  with `pi install <folder>`. Requires Pi 0.99.0 or newer. The platform targets
  are part of the default `agentpack package` set.
- Step 1 of every client section in the install guides and package READMEs is
  installing the client itself when it is missing: desktop apps, VS Code
  extensions and CLIs. The Codex guide now includes the CLI commands.
- Claude Code install guides now cover the VS Code extension: installing from the
  extracted ZIP folder, or from a marketplace URL, without the Claude Code CLI.
- The Claude Code targets are now `claude-cli-and-ide-ext`,
  `claude-cli-and-ide-ext-win` and `claude-cli-and-ide-ext-linux`, since one
  package serves both the CLI and the IDE extension. ZIP names change
  accordingly. The earlier names `claude-code`, `claude-code-win` and
  `claude-code-cli-linux` still work in manifests and with `-t`.
- `agentpack init --description TEXT` records the plugin description at creation
  time for generated packages and local catalogs. Omitting it retains the
  existing placeholder; existing manifests are not overwritten.
- `agentpack pack import DIRECTORY` for complete portable packs containing
  skills, MCP JSON definitions, runtime/config payloads, and `${packageRoot}`
  commands. Generated target artifacts carry the payload and resolve the
  package-root placeholder at the installed bundle/plugin root.
- A self-contained Python/PyInstaller fallback for Claude Desktop HTTP MCPB
  bridges. AgentPack still prefers Go, but can now package the Windows bridge
  without Go when the `bridge-python` optional dependencies are installed.
- `agentpack skill add|remove` and `agentpack mcp add|update|remove` to maintain
  an existing manifest. `skill add` is idempotent and recognises a covering
  parent entry. Edits are round-tripped, so comments and formatting survive.
- `agentpack mcp import FILE.json` to create or (`--update`) merge MCP
  definitions from a client's JSON config: `mcpServers`, `servers` with
  `inputs`, an MCPB `manifest.json`, or a bare server object. Placeholders and
  credential-looking keys become user-supplied declarations; no value is copied.
- `agentpack init` now takes `--name/-n`, `--file/-f` for the manifest filename,
  and `--output/-o` for the folder every artifact goes into (written into the
  manifest and `.gitignore`). It writes **only** the manifest, `.gitignore` and
  `README.md`; pass `--example` to also scaffold a sample skill and MCP server.
- `INSTALL.md` at the repo root: pipx / virtualenv / from-source installation,
  verification, upgrade, uninstall and troubleshooting.
- `dist/INSTALL.md`, generated on every build: an index of every artifact, which
  client it belongs to, per-client install steps and the required-value table.
- `TargetAdapter.install_steps()` and `required_values_table()` are now public,
  so adapters contribute to both the per-target README and the install guide.
- `-f` / `--file` on `validate`, `build`, `package`, `inspect`, `clean` and
  `doctor` to use a specific manifest with any filename. Paths inside it resolve
  relative to the manifest's directory.
- `package` now accepts `--strict` and `--knowledge`, matching `build`.

### Changed

- Standalone Claude Code plugins now declare secure `userConfig` prompts instead
  of requiring edits to secret placeholders. Copilot CLI uses environment
  references, and Windows/Linux CLI guides include token setup for Copilot and
  Codex. Codex retains additional headers alongside bearer-token environment
  authentication. Standalone ZIP packaging and manual hub publishing are unchanged.

- The default knowledge mode is now `served`: a skill's `references/` corpus is
  stripped from artifacts unless you ask for `bundled`. Keeps packages small and
  lets an MCP server keep the corpus current.
- `inspect --format` lost its `-f` short alias, which now means `--file`.
- Manifest load errors exit cleanly with the diagnostic code instead of a
  traceback, whichever entry point is used.
- Claude Desktop's MCPB `manifest.json` `name` field drops server-name tokens
  already present in the package name, then falls back to a short
  deterministic hash (10 hex chars) whenever the result is still longer than
  that. `name` is never shown in the UI (`display_name` is separate), so a
  hard length cap matters more than readability: it's what keeps the
  installed extension's path under Windows' 260-char `MAX_PATH` for portable
  `--onedir` Python runtimes, regardless of username length. See the Windows
  path length note under portable packs in the README.

## [0.1.0] - 2026-08-29

First working release.

### Added

- Canonical project format: `agentpack.yaml`, directory-based skills with a
  `SKILL.md` frontmatter contract, and normalized MCP server definitions
  (`stdio`, `http`, `sse`).
- CLI: `init`, `validate`, `inspect`, `build`, `package`, `list-targets`,
  `clean`, `doctor`, `version`.
- Target adapters: `claude-desktop` (MCPB bundles + skills plugin),
  `claude-code` (plugin + marketplace), `copilot-vscode`, `copilot-intellij`,
  `codex` (TOML), `universal` (loss-free archive).
- `include:` composition so each producing repository keeps its own
  `agentpack.yaml` as the single definition of what it ships.
- Knowledge modes `bundled` / `served`, with a `<!--agentpack-mode:served-->`
  stamp for runtime detection.
- Secret declarations mapped to each client's native mechanism: MCPB
  `user_config`, VS Code `inputs`/`${input:}`, Codex `bearer_token_env_var`, or
  documented `<KEY>` placeholders. Secret values are never embedded.
- HTTP MCP servers reach Claude Desktop through an `npx -y mcp-remote` bridge.
- Deterministic builds: sorted entries, fixed archive timestamps, and a SHA-256
  per target recorded in `dist/agentpack-build.json`.
- Stable diagnostic codes (`AP1001`–`AP3002`) with `--strict` mode.
- Generated per-target install README with required-value tables.
- Adapter registry with an `agentpack.targets` entry-point group for
  third-party adapters.

[Unreleased]: https://github.com/uzigolan/agentpack/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/uzigolan/agentpack/releases/tag/v0.2.0
[0.1.0]: https://github.com/uzigolan/agentpack/releases/tag/v0.1.0
