# AgentPack quick start

Use one package name with every command. AgentPack stores its workspace in
`artifacts/<name>/`; it never imports source material or writes generated
packages anywhere else.

## 1. Create a package

```powershell
agentpack init -n my-agent --display-name "My Agent" --version 1.0.0 --author-name "Keanu Reeves" --description "Skills and MCP tools for my team."
```

`--display-name` sets the package's friendly title, `--version` its initial
version, `--author-name` the author recorded in its manifest, and `--description`
the plugin description used in generated packages and local catalogs.
If omitted, the description remains a placeholder to edit before packaging.
`init` does not overwrite an existing manifest. For a
Claude Desktop MCP extension label, set the MCP server's `--display-name`
with `agentpack mcp add` or `agentpack mcp update`.

Change the package version later:

```powershell
agentpack version set 1.0.1 -n my-agent
```

## 2. Import skills and MCP definitions

```powershell
agentpack skill import "C:\source\skills" -n my-agent
agentpack mcp import "C:\source\mcps\stdio.json" -n my-agent
```

Import an HTTP definition in exactly the same way:

```powershell
agentpack mcp import "C:\source\mcps\http.json" -n my-agent
```

For an HTTP MCP, import only its JSON definition. AgentPack generates the
Claude Desktop MCPB and Windows bridge automatically. The bridge installs on
first use under `%LOCALAPPDATA%\AgentPack\bridge`; a producer repository does
not provide an MCPB or a local runtime.

## 3. Package

```powershell
agentpack package -n my-agent --platform windows --knowledge served
```

For Linux client packages, select the Linux platform explicitly:

```bash
agentpack package -n my-agent --platform linux --knowledge served
```

`--platform` chooses the platform-specific targets and runtime included in the
archives. The default is `windows`.

Use `--knowledge bundled` when skill `references/` files must travel inside
the client packages. `served` ships the `SKILL.md` files and expects the MCP
to provide the larger knowledge at runtime.

Generated files are under:

```text
artifacts\my-agent\dist\packages\
```

Open `artifacts\my-agent\dist\INSTALL.md` after every package command. It
lists the exact generated filenames and installation instructions.

## Install by client

| Client | Install the generated package |
|---|---|
| Claude Desktop | Upload the `.plugin` in **Settings → Manage plugins → Add → Upload plugin**. Install each `.mcpb` in **Settings → Extensions → Install extension**. For HTTP MCPs, enter the endpoint and requested token/header values; AgentPack installs its bridge under `%LOCALAPPDATA%\AgentPack\bridge` automatically. |
| Claude Code | Add the extracted package as a local marketplace, then install its plugin. Run `/plugin configure <plugin>@<plugin>-marketplace` inside Claude Code for requested values, then restart it. |
| Claude Code in VS Code (no CLI needed) | Extract the ZIP to a permanent folder. Type `/plugins` in the Claude chat box, add the extracted folder (the one containing `.claude-plugin`) on the **Marketplaces** tab, then find the plugin under **Available** on the **Plugins** tab and click **Install**. A hosted marketplace URL works in the same field. |
| VS Code GitHub Copilot extension | Extract the Copilot ZIP (HTTP or stdio). In VS Code, press `Ctrl+Shift+P`, run **Chat: Install Plugin from Source**, and enter the absolute path to the extracted folder containing `plugin.json`. Install the plugin directly, not as a marketplace. Run **Developer: Reload Window**, then start a new chat. |
| Codex | Extract the Codex marketplace ZIP. Open Codex **Settings → Codex Settings → Plugins → Add → + Add a marketplace**, then install the listed plugin. Adding a marketplace alone does not switch plugins. Use `codex plugin add <plugin>@<marketplace>`; if an old plugin provides the same MCP, first run `codex plugin remove <old-plugin>@<old-marketplace>`. Set the required environment values from the generated instructions, then reopen Codex and start a new chat. |
| Pi | Extract the Pi ZIP to a permanent folder, set the required environment values from its README, then run `pi install "<folder>"`. Run `/mcp` inside Pi to check the servers. |
| Universal | Keep as an interchange/archive package; clients do not install it directly. |

For Copilot CLI, Codex, and Pi, follow the environment-variable names and shell
commands in the generated README: Windows saves user-level values with
PowerShell; Linux exports them in the terminal used to start the client.
Use only the token, without `Bearer`, for Authorization.
Packages built with embedded credentials are private; do not upload them to
a shared marketplace. AgentPack still generates standalone packages, not a
shared marketplace or an automatic Gitea push.
