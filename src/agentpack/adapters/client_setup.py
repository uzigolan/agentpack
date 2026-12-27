"""Step 1 of every install guide: get the AI client itself when it is missing."""

from __future__ import annotations

import re
from dataclasses import dataclass
from html import escape


@dataclass(frozen=True)
class Client:
    """``intro`` is one Markdown sentence group; CLI clients also carry commands."""

    title: str
    intro: str
    windows: str = ""
    linux: str = ""
    npm: str = ""
    sign_in: str = ""


# Commands and links are taken from each vendor's own installation page.
_CLIENTS = {
    # https://code.claude.com/docs/en/setup
    "claude": Client(
        "the Claude Code CLI",
        "Check with `claude --version`. If the command is not found, run:",
        "irm https://claude.ai/install.ps1 | iex",
        "curl -fsSL https://claude.ai/install.sh | bash",
        "With Node.js 18 or later you can use "
        "`npm install -g @anthropic-ai/claude-code@latest` instead.",
        "Then open a new terminal, run `claude`, and sign in through the browser.",
    ),
    # https://docs.github.com/en/copilot/how-tos/copilot-cli/set-up-copilot-cli/install-copilot-cli
    "copilot": Client(
        "the GitHub Copilot CLI",
        "Check with `copilot --version`. If the command is not found, run:",
        "winget install GitHub.Copilot",
        "curl -fsSL https://gh.io/copilot-install | bash",
        "With Node.js 22 or later you can use `npm install -g @github/copilot` instead.",
        "Then open a new terminal, run `copilot`, and enter `/login` to sign in.",
    ),
    # https://github.com/openai/codex
    "codex": Client(
        "the Codex CLI",
        "Check with `codex --version`. If the command is not found, run:",
        'powershell -ExecutionPolicy ByPass -c "irm https://chatgpt.com/codex/install.ps1 | iex"',
        "curl -fsSL https://chatgpt.com/codex/install.sh | sh",
        "With Node.js you can use `npm install -g @openai/codex` instead.",
        "Then open a new terminal, run `codex`, and choose **Sign in with ChatGPT**.",
    ),
    # https://docs.earendil.com/pi/latest/quickstart
    "pi": Client(
        "the Pi CLI",
        "Check with `pi --version`. If the command is not found, run:",
        'powershell -c "irm https://pi.dev/install.ps1 | iex"',
        "curl -fsSL https://pi.dev/install.sh | sh",
        "With Node.js 22.19 or later you can use "
        "`npm install -g --ignore-scripts @earendil-works/pi-coding-agent` instead.",
        "Then open a new terminal, run `pi`, and enter `/login` to choose a provider.",
    ),
    # https://claude.com/download
    "claude-desktop": Client(
        "Claude Desktop",
        "Download it from https://claude.com/download, open it, and sign in.",
    ),
    # https://code.claude.com/docs/en/vs-code
    "claude-vscode": Client(
        "the Claude Code extension for VS Code",
        "In VS Code 1.94 or later, open **Extensions** (`Ctrl+Shift+X`), search for "
        "`anthropic.claude-code`, and click **Install**. Then click the Claude icon and sign in.",
    ),
    # https://code.visualstudio.com/docs/copilot/setup
    "copilot-vscode": Client(
        "VS Code with GitHub Copilot",
        "Download VS Code from https://code.visualstudio.com/download and open it. To set up "
        "Copilot, click **Sign In** in the title bar and sign in with GitHub.",
    ),
    "copilot-intellij": Client(
        "GitHub Copilot in IntelliJ IDEA",
        "In IntelliJ IDEA, open **Settings → Plugins → Marketplace**, install "
        "**GitHub Copilot**, and sign in with GitHub.",
    ),
    # https://docs.github.com/en/copilot/get-started/quickstart-copilot-app
    "copilot-app": Client(
        "the GitHub Copilot App",
        "Download it from https://docs.github.com/en/copilot/get-started/quickstart-copilot-app, "
        "open it, and click **Sign in to GitHub**.",
    ),
    # https://developers.openai.com/codex/app
    "codex-app": Client(
        "the Codex app",
        "Download it from https://developers.openai.com/codex/app, open it, and sign in with "
        "your ChatGPT account.",
    ),
}

_TARGETS = {
    "claude-cli-and-ide-ext": "claude",
    "claude-code": "claude",
    "claude-code-cli": "claude",
    "claude-desktop": "claude-desktop",
    "copilot": "copilot-vscode",
    "copilot-cli": "copilot",
    "codex": "codex-app",
    "codex-cli": "codex",
    "pi": "pi",
}
_NUMBERED = re.compile(r"^(\d+)\. ")


def _commands(client: Client, platform: str | None) -> list[tuple[str, str, str]]:
    rows = [
        ("Windows", "Windows (PowerShell)", "powershell", client.windows),
        ("Linux", "Linux (Bash)", "bash", client.linux),
    ]
    return [
        (label, shell, command)
        for key, label, shell, command in rows
        if command and platform in (None, key)
    ]


def _lead(client: Client) -> str:
    return f"**If it is not installed yet, install {client.title}.** {client.intro}"


def client_setup_text(name: str) -> str:
    """The setup step as one unnumbered line, for clients without commands."""
    return _lead(_CLIENTS[name])


def _step(name: str, platform: str | None, prefix: str, indent: str) -> list[str]:
    client = _CLIENTS[name]
    lines = [f"{prefix}{_lead(client)}"]
    commands = _commands(client, platform)
    for label, shell, command in commands:
        lines += ["", f"{indent}{label}:", "", f"{indent}```{shell}"]
        lines += [f"{indent}{command}", f"{indent}```"]
    if commands:
        lines += ["", f"{indent}{client.npm}", "", f"{indent}{client.sign_in}", ""]
    return lines


def with_client_step(name: str, steps: list[str], platform: str | None = None) -> list[str]:
    """Put client setup first and renumber the steps up to the next heading."""
    shifted: list[str] = []
    numbered = False
    in_section = True
    for line in steps:
        in_section = in_section and not line.startswith("#")
        match = _NUMBERED.match(line) if in_section else None
        if match:
            numbered = True
            line = f"{int(match[1]) + 1}. {line[match.end():]}"
        shifted.append(line)
    if numbered:
        return [*_step(name, platform, "1. ", "   "), *shifted]
    return [
        *_step(name, platform, "**Step 1.** ", ""),
        "",
        "**Step 2.** Install the package.",
        "",
        *steps,
    ]


def with_client_step_for_target(target: str, steps: list[str]) -> list[str]:
    """Same, for a build target name. Targets without a client are unchanged."""
    base, platform = target, None
    for suffix, name in (("-win", "Windows"), ("-linux", "Linux")):
        if target.endswith(suffix):
            base, platform = target.removesuffix(suffix), name
    client = _TARGETS.get(base)
    return with_client_step(client, steps, platform) if client else steps


def inline_html(text: str) -> str:
    """Render the bold, code and link spans used in shared Markdown steps."""
    html = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", escape(text))
    html = re.sub(r"`(.+?)`", r"<code>\1</code>", html)
    return re.sub(r"(https://[^\s<]*[^\s<.,])", r'<a href="\1">\1</a>', html)


def client_setup_html(name: str, platform: str | None = None) -> str:
    """The setup step as an HTML list item."""
    client = _CLIENTS[name]
    commands = "".join(
        f"<p>{label}:</p><pre><code>{escape(command)}</code></pre>"
        for label, _, command in _commands(client, platform)
    )
    if commands:
        commands += f"<p>{inline_html(client.npm)}</p><p>{inline_html(client.sign_in)}</p>"
    return f"<li>{inline_html(_lead(client))}{commands}</li>"
