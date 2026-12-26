"""agentpack command line interface."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Annotated

import typer
import yaml

from agentpack import API_VERSION, __version__
from agentpack.core import edit, mcp_import, scaffold
from agentpack.core.builder import _package_archive_labels, _safe_segment
from agentpack.core.builder import build as run_build
from agentpack.core.diagnostics import AP1001, AP1003, AgentPackError, Diagnostics, Severity
from agentpack.core.fsutil import clean_dir, copy_tree, ensure_inside, iter_files, remove_tree
from agentpack.core.loader import load_package, resolve_manifest
from agentpack.core.package_docs import write_guides
from agentpack.core.registry import registry
from agentpack.core.validator import validate as run_validate
from agentpack.models.package import KnowledgeMode

app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    help="Author AI agent capabilities once; package them for many AI clients.",
)

ProjectOpt = Annotated[
    Path, typer.Option("--project", "-p", help="Project directory (default: search upwards).")
]
FileOpt = Annotated[
    Path | None,
    typer.Option(
        "--file",
        "-f",
        help="Manifest to use, any filename. Paths inside it resolve relative to it.",
    ),
]
TargetOpt = Annotated[
    list[str] | None, typer.Option("--target", "-t", help="Target to build. Repeatable.")
]
PlatformOpt = Annotated[
    str,
    typer.Option(
        "--platform",
        help=(
            "Default package platform: windows or linux. Explicit --target values take precedence."
        ),
    ),
]

_PACKAGE_TARGETS = {
    "windows": (
        "universal-win",
        "claude-desktop-win",
        "claude-cli-and-ide-ext-win",
        "copilot-win",
        "copilot-cli-win",
        "codex-win",
        "pi-win",
    ),
    "linux": (
        "universal-linux",
        "claude-cli-and-ide-ext-linux",
        "copilot-cli-linux",
        "codex-cli-linux",
        "pi-linux",
    ),
}
PackageNameOpt = Annotated[
    str | None,
    typer.Option("--name", "-n", help="Package workspace name under artifacts/."),
]


def _echo_diagnostics(diags: Diagnostics) -> None:
    colors = {
        Severity.ERROR: typer.colors.RED,
        Severity.WARNING: typer.colors.YELLOW,
        Severity.INFO: typer.colors.CYAN,
    }
    for d in diags:
        typer.secho(d.render(), fg=colors[d.severity])


def _fail(exc: AgentPackError) -> typer.Exit:
    typer.secho(f"ERROR {exc}", fg=typer.colors.RED)
    return typer.Exit(code=1)


def _selected_manifest(file: Path | None, package_name: str | None) -> Path | None:
    if file is not None and package_name is not None:
        raise AgentPackError(AP1001, "use either --file or --name, not both")
    return Path("artifacts") / package_name / "agentpack.yaml" if package_name else file


def _load(project: Path, file: Path | None = None, package_name: str | None = None) -> tuple:
    diags = Diagnostics()
    try:
        selected = _selected_manifest(file, package_name)
        package = load_package(selected if selected is not None else project, diags)
    except AgentPackError as exc:
        raise _fail(exc) from None
    return package, diags


def main() -> None:
    """Console entry point: turn AgentPackError into a clean exit."""
    try:
        app()
    except AgentPackError as exc:
        typer.secho(f"ERROR {exc}", fg=typer.colors.RED)
        raise SystemExit(1) from None


@app.command()
def init(
    directory: Annotated[
        Path | None,
        typer.Argument(help="Project directory (default: artifacts/<package-name>)."),
    ] = None,
    name: Annotated[
        str | None, typer.Option("--name", "-n", help="Package name (default: directory name).")
    ] = None,
    file: Annotated[
        str, typer.Option("--file", "-f", help="Manifest filename to create.")
    ] = "agentpack.yaml",
    output: Annotated[
        str, typer.Option("--output", "-o", help="Folder every generated artifact goes into.")
    ] = "dist",
    package_version: Annotated[
        str, typer.Option("--version", help="Initial package version (default: 0.1.0).")
    ] = "0.1.0",
    display_name: Annotated[
        str | None,
        typer.Option(
            "--display-name", help="Initial metadata.displayName (default: title-cased name)."
        ),
    ] = None,
    author_name: Annotated[
        str,
        typer.Option("--author-name", help="Initial metadata.authors[0].name value."),
    ] = scaffold.DEFAULT_AUTHOR_NAME,
    description: Annotated[
        str,
        typer.Option("--description", help="Initial metadata.description for generated plugins."),
    ] = scaffold.DEFAULT_DESCRIPTION,
    example: Annotated[
        bool,
        typer.Option("--example", help="Also scaffold an example skill and MCP server."),
    ] = False,
) -> None:
    """Scaffold a package workspace. Defaults to artifacts/<package-name>."""
    package_name = name or (directory.resolve().name if directory is not None else Path.cwd().name)
    project_dir = directory or Path("artifacts") / package_name
    created = scaffold.init_project(
        project_dir,
        package_name,
        file,
        example=example,
        output=output,
        version=package_version,
        display_name=display_name,
        author_name=author_name,
        description=description,
    )
    if not created:
        typer.secho(
            f"Nothing to do: {project_dir} already has these files.", fg=typer.colors.YELLOW
        )
        return

    typer.secho(f"Created {package_name} in {project_dir}", fg=typer.colors.GREEN)
    for path in created:
        typer.echo(f"  {path}")

    typer.echo(f"\nArtifacts will be written to {output}/.")
    if not example:
        typer.echo(
            "\nNext steps:\n"
            f"  agentpack version set {package_version} -n {package_name}  # change version later\n"
            f"  agentpack skill import C:\\path\\to\\skills -n {package_name}\n"
            f"  agentpack mcp import path\\to\\mcp.json -n {package_name}\n"
            f"  agentpack package -n {package_name} --knowledge served\n"
            f"\nThen open artifacts\\{package_name}\\{output}\\INSTALL.md "
            "for client installation steps."
        )
    if file not in ("agentpack.yaml", "agentpack.yml"):
        typer.echo(f"\nPass -f {file} to every command, or rename it to agentpack.yaml.")


@app.command()
def validate(
    project: ProjectOpt = Path("."),
    file: FileOpt = None,
    package_name: PackageNameOpt = None,
    target: TargetOpt = None,
) -> None:
    """Validate the canonical project and its target compatibility."""
    pkg, diags = _load(project, file, package_name)
    diags.extend(run_validate(pkg, list(target) if target else None))
    _echo_diagnostics(diags)

    if diags.has_errors():
        typer.secho(f"Validation failed ({len(diags.errors)} error(s)).", fg=typer.colors.RED)
        raise typer.Exit(code=1)

    typer.secho(
        f"OK: {len(pkg.skills)} skill(s), {len(pkg.mcp_servers)} MCP server(s), "
        f"{len(pkg.targets)} target(s), {len(diags.warnings)} warning(s).",
        fg=typer.colors.GREEN,
    )


@app.command()
def inspect(
    project: ProjectOpt = Path("."),
    file: FileOpt = None,
    package_name: PackageNameOpt = None,
    format: Annotated[str, typer.Option("--format", help="yaml or json")] = "yaml",
) -> None:
    """Print the normalized model that adapters receive."""
    pkg, _ = _load(project, file, package_name)
    data = json.loads(pkg.model_dump_json(by_alias=True, exclude_none=True))
    typer.echo(
        json.dumps(data, indent=2)
        if format == "json"
        else yaml.safe_dump(data, sort_keys=False, allow_unicode=True)
    )


@app.command()
def build(
    project: ProjectOpt = Path("."),
    file: FileOpt = None,
    package_name: PackageNameOpt = None,
    target: TargetOpt = None,
    output: Annotated[Path | None, typer.Option("--output", "-o")] = None,
    strict: Annotated[bool, typer.Option("--strict", help="Fail on any warning.")] = False,
    knowledge: Annotated[
        KnowledgeMode | None,
        typer.Option("--knowledge", help="Ship skill references/ or have an MCP serve them."),
    ] = None,
    archive: Annotated[
        bool, typer.Option("--archive", help="Also emit distributable archives.")
    ] = False,
    embed_token: Annotated[
        bool,
        typer.Option(
            "--embed-token",
            "--embed-copilot-token",
            help="Prompt for and embed a bearer token in Copilot and Codex packages.",
        ),
    ] = False,
    reveal_secrets: Annotated[
        bool,
        typer.Option(
            "--reveal-secrets",
            help="Also write mcp.json into a universal package with already-imported "
            "header/env secrets decoded, for local/internal use. Off by default: the "
            "universal archive is otherwise safe to share or re-import as-is.",
        ),
    ] = False,
) -> None:
    """Build client packages into dist/."""
    manifest, doc = _open_manifest(project, file, package_name)
    refreshed = _refresh_imported_portable_payload(manifest, doc)
    pkg, diags = _load(project, file, package_name)
    if diags.has_errors():
        _echo_diagnostics(diags)
        raise typer.Exit(code=1)
    if knowledge:
        pkg.build.knowledge = knowledge
    if embed_token:
        selected = list(target) if target else pkg.targets
        supported = {"copilot", "codex"}
        if not supported.intersection(selected):
            typer.secho(
                "--embed-token requires the copilot or codex target.", fg=typer.colors.RED
            )
            raise typer.Exit(code=2)
        token = typer.prompt("Bearer token (token only)", hide_input=True).strip()
        if not token:
            typer.secho("Bearer token cannot be empty.", fg=typer.colors.RED)
            raise typer.Exit(code=2)
        # Runtime-only options: never written into agentpack.yaml.
        for target_name in supported.intersection(selected):
            pkg.target_options.setdefault(target_name, {})["_embedded_bearer_token"] = token
    if reveal_secrets:
        selected = list(target) if target else pkg.targets
        if "universal" not in selected:
            typer.secho("--reveal-secrets requires the universal target.", fg=typer.colors.RED)
            raise typer.Exit(code=2)
        # Runtime-only option: never written into agentpack.yaml.
        pkg.target_options.setdefault("universal", {})["_reveal_secrets"] = True

    summary = run_build(
        pkg,
        targets=list(target) if target else None,
        output_dir=output,
        strict=strict,
        archive=archive,
    )
    _echo_diagnostics(summary.diagnostics)

    if not summary.ok:
        typer.secho("Build failed.", fg=typer.colors.RED)
        raise typer.Exit(code=1)
    if strict and summary.diagnostics.warnings:
        typer.secho("Build failed (strict mode: warnings present).", fg=typer.colors.RED)
        raise typer.Exit(code=1)

    if refreshed:
        typer.secho("Refreshed imported portable payload.", fg=typer.colors.GREEN)
    typer.echo("")
    typer.echo(f"{'TARGET':<36}{'TYPE':<24}{'FILES':>6}")
    for result in summary.results:
        typer.echo(f"{result.target:<36}{result.artifact_type.value:<24}{len(result.files):>6}")
        for path in result.archives:
            typer.echo(f"{'':<36}{path}")
    if summary.install_guide_path:
        typer.secho(f"\nInstall guide:  {summary.install_guide_path}", fg=typer.colors.GREEN)
    if summary.manifest_path:
        typer.echo(f"Build manifest: {summary.manifest_path}")


@app.command(name="package")
def package_cmd(
    project: ProjectOpt = Path("."),
    file: FileOpt = None,
    package_name: PackageNameOpt = None,
    target: TargetOpt = None,
    platform: PlatformOpt = "windows",
    output: Annotated[Path | None, typer.Option("--output", "-o")] = None,
    strict: Annotated[bool, typer.Option("--strict", help="Fail on any warning.")] = False,
    knowledge: Annotated[
        KnowledgeMode | None,
        typer.Option("--knowledge", help="Ship skill references/ or have an MCP serve them."),
    ] = None,
    embed_token: Annotated[
        bool,
        typer.Option(
            "--embed-token",
            "--embed-copilot-token",
            help="Prompt for and embed a bearer token in Copilot and Codex packages.",
        ),
    ] = False,
    reveal_secrets: Annotated[
        bool,
        typer.Option(
            "--reveal-secrets",
            help="Also write mcp.json into a universal package with already-imported "
            "header/env secrets decoded, for local/internal use. Off by default: the "
            "universal archive is otherwise safe to share or re-import as-is.",
        ),
    ] = False,
) -> None:
    """Build and emit distributable archives (dist/packages/)."""
    if platform not in _PACKAGE_TARGETS:
        typer.secho("--platform must be 'windows' or 'linux'.", fg=typer.colors.RED)
        raise typer.Exit(code=2)
    selected_targets = list(target) if target else list(_PACKAGE_TARGETS[platform])
    build(
        project=project,
        file=file,
        package_name=package_name,
        target=selected_targets,
        output=output,
        strict=strict,
        knowledge=knowledge,
        archive=True,
        embed_token=embed_token,
        reveal_secrets=reveal_secrets,
    )


@app.command(name="target-install")
def target_install(
    packages_dir: Annotated[
        Path,
        typer.Argument(help="Folder containing the finished target packages."),
    ],
    output: Annotated[
        Path | None,
        typer.Option("--output", "-o", help="Folder for INSTALL.md and INSTALL.html."),
    ] = None,
) -> None:
    """Create standalone Markdown and HTML install guides from package files only."""
    try:
        markdown, html, artifacts = write_guides(packages_dir, output)
    except AgentPackError as exc:
        raise _fail(exc) from None
    typer.secho(f"Markdown guide: {markdown}", fg=typer.colors.GREEN)
    typer.secho(f"HTML guide:     {html}", fg=typer.colors.GREEN)
    typer.echo(f"Detected {len(artifacts)} package artifact(s).")


@app.command(name="docs")
def docs_cmd(
    path: Annotated[
        Path | None,
        typer.Argument(
            help=(
                "Folder containing packages or an artifact/project root (default: search packages)."
            ),
        ),
    ] = None,
    project: ProjectOpt = Path("."),
    file: FileOpt = None,
    package_name: PackageNameOpt = None,
    output: Annotated[
        Path | None,
        typer.Option("--output", "-o", help="Folder for generated install guides."),
    ] = None,
) -> None:
    """Update or regenerate HTML and Markdown install guides."""
    suffix = None
    packages_dir: Path | None = None

    if path is not None:
        if (path / "packages").is_dir():
            packages_dir = path / "packages"
        elif (path / "dist" / "packages").is_dir():
            packages_dir = path / "dist" / "packages"
        elif path.is_dir():
            packages_dir = path
        else:
            raise _fail(AgentPackError(AP1003, f"directory not found: {path}"))
    else:
        try:
            pkg, _ = _load(project, file, package_name)
            candidate = pkg.project_dir / pkg.build.output / "packages"
            if candidate.is_dir():
                packages_dir = candidate
                suffix = "-".join(
                    [*_package_archive_labels(pkg), _safe_segment(pkg.metadata.version)]
                )
        except Exception:
            pass
        if packages_dir is None:
            for fallback in (project / "dist" / "packages", Path("dist/packages")):
                if fallback.is_dir():
                    packages_dir = fallback
                    break

    if packages_dir is None or not packages_dir.is_dir():
        raise _fail(
            AgentPackError(
                AP1003,
                f"packages directory not found: {packages_dir or 'dist/packages'}",
            )
        )

    out_dir = output or packages_dir
    try:
        written_guides: list[Path] = []
        if suffix:
            md1, html1, artifacts = write_guides(
                packages_dir, output_dir=out_dir, name_suffix=suffix
            )
            written_guides.extend([md1, html1])
        md2, html2, artifacts = write_guides(packages_dir, output_dir=out_dir)
        written_guides.extend([md2, html2])
    except AgentPackError as exc:
        raise _fail(exc) from None

    for g in sorted(set(written_guides)):
        typer.secho(f"Updated guide: {g}", fg=typer.colors.GREEN)
    typer.echo(f"Detected {len(artifacts)} package artifact(s).")


@app.command(name="update-docs")
def update_docs_cmd(
    path: Annotated[
        Path | None,
        typer.Argument(
            help=(
                "Folder containing packages or an artifact/project root (default: search packages)."
            ),
        ),
    ] = None,
    project: ProjectOpt = Path("."),
    file: FileOpt = None,
    package_name: PackageNameOpt = None,
    output: Annotated[
        Path | None,
        typer.Option("--output", "-o", help="Folder for generated install guides."),
    ] = None,
) -> None:
    """Update or regenerate HTML and Markdown install guides."""
    docs_cmd(path=path, project=project, file=file, package_name=package_name, output=output)


@app.command(name="list-targets")
def list_targets(
    verbose: Annotated[bool, typer.Option("--verbose", "-v")] = False,
) -> None:
    """List registered target adapters."""
    for adapter in registry.all():
        caps = adapter.capabilities()
        flag = " (experimental)" if caps.experimental else ""
        typer.echo(f"{adapter.name:<36}{caps.artifact_type.value}{flag}")
        if verbose:
            typer.echo(
                f"{'':<36}skills={caps.skills.value} stdio={caps.mcp_stdio.value} "
                f"http={caps.mcp_http.value} user-config={caps.user_config.value} "
                f"hooks={caps.hooks.value}"
            )


@app.command()
def clean(
    project: ProjectOpt = Path("."),
    file: FileOpt = None,
    package_name: PackageNameOpt = None,
    output: Annotated[Path | None, typer.Option()] = None,
) -> None:
    """Remove the build output directory."""
    pkg, _ = _load(project, file, package_name)
    out = output or (pkg.project_dir / pkg.build.output)
    if out.exists():
        try:
            remove_tree(out)
        except AgentPackError as exc:
            raise _fail(exc) from None
        typer.secho(f"Removed {out}", fg=typer.colors.GREEN)
    else:
        typer.echo(f"Nothing to clean at {out}")


@app.command()
def doctor(
    project: ProjectOpt = Path("."), file: FileOpt = None, package_name: PackageNameOpt = None
) -> None:
    """Report environment and project health."""
    import sys

    typer.echo(f"agentpack   {__version__}")
    typer.echo(f"apiVersion  {API_VERSION}")
    typer.echo(f"python      {sys.version.split()[0]}")
    typer.echo(f"targets     {', '.join(registry.names())}")
    try:
        selected = _selected_manifest(file, package_name)
        manifest = resolve_manifest(selected if selected is not None else project)
        typer.secho(f"manifest    {manifest}", fg=typer.colors.GREEN)
        pkg, diags = _load(project, manifest)
        typer.echo(f"skills      {len(pkg.skills)}")
        typer.echo(f"mcp servers {len(pkg.mcp_servers)}")
        _echo_diagnostics(diags)
    except AgentPackError as exc:
        typer.secho(f"manifest    none ({exc})", fg=typer.colors.YELLOW)


version_app = typer.Typer(invoke_without_command=True, help="Show or set package versions.")
app.add_typer(version_app, name="version")


@version_app.callback()
def version(ctx: typer.Context) -> None:
    """Print the AgentPack version when no version subcommand is supplied."""
    if ctx.invoked_subcommand is None:
        typer.echo(__version__)


# --------------------------------------------------------------------------
# Manifest editing
# --------------------------------------------------------------------------
skill_app = typer.Typer(no_args_is_help=True, help="Register skill paths in the manifest.")
agent_app = typer.Typer(no_args_is_help=True, help="Import Copilot custom agents.")
mcp_app = typer.Typer(no_args_is_help=True, help="Manage MCP server definitions.")
pack_app = typer.Typer(no_args_is_help=True, help="Import complete portable capability packs.")
app.add_typer(skill_app, name="skill")
app.add_typer(agent_app, name="agent")
app.add_typer(mcp_app, name="mcp")
app.add_typer(pack_app, name="pack")


def _open_manifest(project: Path, file: Path | None, package_name: str | None = None):
    try:
        selected = _selected_manifest(file, package_name)
        manifest = resolve_manifest(selected if selected is not None else project)
    except AgentPackError as exc:
        raise _fail(exc) from None
    return manifest, edit.read_doc(manifest)


@version_app.command("set")
def set_package_version(
    value: Annotated[str, typer.Argument(help="New package version, for example 1.2.3.")],
    project: ProjectOpt = Path("."),
    file: FileOpt = None,
    package_name: PackageNameOpt = None,
) -> None:
    """Set metadata.version in a package workspace manifest."""
    manifest, doc = _open_manifest(project, file, package_name)
    metadata = doc.setdefault("metadata", {})
    previous = metadata.get("version")
    metadata["version"] = value
    edit.write_doc(manifest, doc)
    typer.secho(
        f"Package version: {previous or 'unset'} -> {value}", fg=typer.colors.GREEN
    )


displayname_app = typer.Typer(
    invoke_without_command=True, help="Show or set the package display name."
)
app.add_typer(displayname_app, name="display-name")


@displayname_app.command("set")
def set_package_display_name(
    value: Annotated[str, typer.Argument(help='New display name, for example "RAD (Local)".')],
    project: ProjectOpt = Path("."),
    file: FileOpt = None,
    package_name: PackageNameOpt = None,
) -> None:
    """Set metadata.displayName in a package workspace manifest."""
    manifest, doc = _open_manifest(project, file, package_name)
    metadata = doc.setdefault("metadata", {})
    previous = metadata.get("displayName")
    metadata["displayName"] = value
    edit.write_doc(manifest, doc)
    typer.secho(
        f"Package display name: {previous or 'unset'} -> {value}", fg=typer.colors.GREEN
    )


def _relative_to_manifest(manifest: Path, path: str, key: str) -> str:
    """Accept an absolute or relative path; store it relative to the manifest."""
    root = manifest.parent.resolve()
    candidate = Path(path)
    resolved = (candidate if candidate.is_absolute() else manifest.parent / candidate).resolve()

    if resolved != root and root not in resolved.parents:
        typer.secho(
            f"ERROR: {resolved} is outside the project.\n"
            f"       Everything under '{key}:' must live at or below {root}, because paths\n"
            "       resolve relative to the manifest. Either move the manifest to a\n"
            "       directory above it, or use 'include:' to compose another project.",
            fg=typer.colors.RED,
        )
        raise typer.Exit(code=1)

    return edit.normalize(resolved.relative_to(root).as_posix() or ".")


def _portable_descriptor(source: Path) -> dict:
    descriptor_path = source / "pack.json"
    if not source.is_dir() or not descriptor_path.is_file():
        raise AgentPackError(AP1001, f"portable pack not found: {source}")
    try:
        descriptor = json.loads(descriptor_path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise AgentPackError(AP1001, f"invalid {descriptor_path}: {exc}") from None
    if descriptor.get("portable") is not True:
        raise AgentPackError(AP1001, "pack.json does not declare portable: true")
    return descriptor


def _portable_payload_sources(source: Path) -> tuple[list[Path], list[Path]]:
    payload_sources = [
        path for path in (source / "runtime", source / "config") if path.is_dir()
    ]
    payload_files = [
        path
        for path in (source / "pack.json", source / "README.md", source / "VERSION")
        if path.is_file()
    ]
    if not payload_sources:
        raise AgentPackError(AP1001, "portable pack has no runtime/ or config/ payload")
    return payload_sources, payload_files


def _refresh_imported_portable_payload(manifest: Path, doc: dict) -> bool:
    portable_raw = doc.get("portablePack")
    if not isinstance(portable_raw, dict) or not portable_raw.get("importedFrom"):
        return False

    raw_source = Path(str(portable_raw["importedFrom"]))
    source = (raw_source if raw_source.is_absolute() else manifest.parent / raw_source).resolve()
    try:
        _portable_descriptor(source)
        payload_sources, payload_files = _portable_payload_sources(source)
        payload_dest = ensure_inside(
            manifest.parent, manifest.parent / str(portable_raw.get("path") or "portable")
        )
        clean_dir(payload_dest)
        for payload_source in payload_sources:
            copy_tree(payload_source, payload_dest / payload_source.name)
        for payload_file in payload_files:
            shutil.copy2(payload_file, payload_dest / payload_file.name)
    except AgentPackError as exc:
        raise _fail(exc) from None
    return True


@pack_app.command("import")
def pack_import(
    source: Annotated[
        Path,
        typer.Argument(help="Portable pack directory containing pack.json, skills and mcps."),
    ],
    project: ProjectOpt = Path("."),
    file: FileOpt = None,
    package_name: PackageNameOpt = None,
    overwrite: Annotated[
        bool,
        typer.Option("--overwrite", help="Replace existing imported files without asking."),
    ] = False,
) -> None:
    """Import a producer pack as skills, MCP definitions and a portable runtime."""
    manifest, doc = _open_manifest(project, file, package_name)
    source = source.resolve()
    try:
        descriptor = _portable_descriptor(source)
    except AgentPackError as exc:
        raise _fail(exc) from None

    skills_source = source / "skills"
    mcp_names = descriptor.get("mcps") or []
    try:
        mcp_sources = [ensure_inside(source, source / "mcps" / str(name)) for name in mcp_names]
    except AgentPackError as exc:
        raise _fail(exc) from None
    if not mcp_sources:
        mcp_sources = sorted((source / "mcps").glob("*.json")) if (source / "mcps").is_dir() else []
    missing = [path for path in mcp_sources if not path.is_file()]
    if missing:
        typer.secho(f"ERROR: MCP definition not found: {missing[0]}", fg=typer.colors.RED)
        raise typer.Exit(code=1)

    try:
        payload_sources, payload_files = _portable_payload_sources(source)
    except AgentPackError as exc:
        raise _fail(exc) from None

    imported_documents: list[tuple[str, dict]] = []
    for mcp_source in mcp_sources:
        try:
            imported_documents.extend(
                mcp_import.servers_from_json(mcp_import.load_json(mcp_source), None)
            )
        except AgentPackError as exc:
            raise _fail(exc) from None
    server_names = [name for name, _ in imported_documents]
    duplicates = sorted({name for name in server_names if server_names.count(name) > 1})
    if duplicates:
        typer.secho(
            f"ERROR: duplicate MCP server(s) in portable pack: {', '.join(duplicates)}",
            fg=typer.colors.RED,
        )
        raise typer.Exit(code=1)

    placeholder = descriptor.get("package_root_placeholder", "${packageRoot}")
    if not isinstance(placeholder, str) or not placeholder:
        typer.secho(
            "ERROR: package_root_placeholder must be a non-empty string",
            fg=typer.colors.RED,
        )
        raise typer.Exit(code=1)

    skills_dest = manifest.parent / "skills"
    payload_dest = manifest.parent / "portable"
    mcp_dir = edit.default_dir(doc, "mcp", edit.DEFAULT_MCP_DIR)
    planned: list[tuple[Path, Path]] = []
    if skills_source.is_dir():
        planned.extend(
            (skills_source / rel, skills_dest / rel) for rel in iter_files(skills_source)
        )
    for payload_source in payload_sources:
        planned.extend(
            (payload_source / rel, payload_dest / payload_source.name / rel)
            for rel in iter_files(payload_source)
        )
    planned.extend((path, payload_dest / path.name) for path in payload_files)
    mcp_targets = [
        manifest.parent / mcp_dir / f"{server_name}.yaml"
        for server_name, _ in imported_documents
    ]
    conflicts = [destination for _, destination in planned if destination.exists()]
    conflicts.extend(target for target in mcp_targets if target.exists())
    if conflicts and not overwrite:
        overwrite = typer.confirm(
            f"Import would overwrite {len(conflicts)} existing file(s). Overwrite?", default=False
        )
    if conflicts and not overwrite:
        typer.secho("Import cancelled; existing files were left unchanged.", fg=typer.colors.YELLOW)
        raise typer.Exit(code=1)

    if overwrite and payload_dest.exists():
        try:
            clean_dir(payload_dest)
        except AgentPackError as exc:
            raise _fail(exc) from None
    for original, destination in planned:
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(original, destination)

    imported_servers = 0
    for server_name, server_doc in imported_documents:
        target = manifest.parent / mcp_dir / f"{server_name}.yaml"
        edit.write_doc(target, server_doc)
        imported_servers += 1

    if skills_source.is_dir():
        edit.add_entry(doc, "skills", "skills")
    if imported_servers:
        edit.add_entry(doc, "mcp", mcp_dir)
    doc["portablePack"] = {
        "path": "portable",
        "packageRootPlaceholder": placeholder,
        "importedFrom": str(source),
        **({"runtime": descriptor["runtime"]} if descriptor.get("runtime") else {}),
        **(
            {"mutableConfig": descriptor["mutable_config"]}
            if descriptor.get("mutable_config")
            else {}
        ),
    }
    if descriptor.get("knowledge") in {"served", "bundled"}:
        doc.setdefault("build", {})["knowledge"] = descriptor["knowledge"]
    edit.write_doc(manifest, doc)

    skill_count = len(list(skills_source.glob("*/SKILL.md"))) if skills_source.is_dir() else 0
    typer.secho(f"Imported portable pack: {source.name}", fg=typer.colors.GREEN)
    typer.echo(f"Skills: {skill_count}; MCP servers: {imported_servers}; payload: portable/")


@skill_app.command("add")
def skill_add(
    path: Annotated[str, typer.Argument(help="Skill directory, relative to the manifest.")],
    project: ProjectOpt = Path("."),
    file: FileOpt = None,
    package_name: PackageNameOpt = None,
) -> None:
    """Register a skill path. Does nothing if it is already covered."""
    manifest, doc = _open_manifest(project, file, package_name)
    relative = _relative_to_manifest(manifest, path, "skills")

    covering = edit.covering_entry(doc, "skills", relative)
    if covering:
        typer.secho(
            f"Already registered via 'skills: {covering}' — nothing to change.",
            fg=typer.colors.YELLOW,
        )
    else:
        edit.add_entry(doc, "skills", relative)
        edit.write_doc(manifest, doc)
        typer.secho(f"Registered skills: {relative}", fg=typer.colors.GREEN)

    target = manifest.parent / relative
    if (target / "SKILL.md").is_file():
        return
    found = sorted(p.parent.name for p in target.glob("*/SKILL.md")) if target.is_dir() else []
    if found:
        typer.echo(f"{len(found)} skill(s): {', '.join(found)}")
    else:
        typer.secho(
            f"Note: no SKILL.md found under {relative} yet.", fg=typer.colors.YELLOW
        )


@skill_app.command("import")
def skill_import(
    source: Annotated[Path, typer.Argument(help="Skill folder or ZIP to copy into this package.")],
    project: ProjectOpt = Path("."),
    file: FileOpt = None,
    package_name: PackageNameOpt = None,
    overwrite: Annotated[
        bool,
        typer.Option("--overwrite", help="Replace existing imported skill files without asking."),
    ] = False,
) -> None:
    """Copy a skill collection into this package, then register it once."""
    manifest, doc = _open_manifest(project, file, package_name)
    source = source.resolve()
    if not source.exists() or not (source.is_dir() or source.suffix.lower() == ".zip"):
        typer.secho(f"ERROR: skill source not found or unsupported: {source}", fg=typer.colors.RED)
        raise typer.Exit(code=1)

    destination = manifest.parent / "skills"
    if source.is_dir():
        target_dir = destination / source.name if (source / "SKILL.md").is_file() else destination
        source_files = iter_files(source)
        conflicts = [target_dir / rel for rel in source_files if (target_dir / rel).exists()]
        if conflicts and not overwrite:
            overwrite = typer.confirm(
                f"Import would overwrite {len(conflicts)} existing file(s) in {target_dir}. "
                "Overwrite?",
                default=False,
            )
        if conflicts and not overwrite:
            typer.secho(
                "Import cancelled; existing skills were left unchanged.", fg=typer.colors.YELLOW
            )
            raise typer.Exit(code=1)
        copy_tree(source, target_dir)
    else:
        target = destination / source.name
        if target.exists() and not overwrite:
            overwrite = typer.confirm(f"{target} already exists. Overwrite?", default=False)
        if target.exists() and not overwrite:
            typer.secho(
                "Import cancelled; existing skill ZIP was left unchanged.", fg=typer.colors.YELLOW
            )
            raise typer.Exit(code=1)
        destination.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)

    edit.add_entry(doc, "skills", "skills")
    edit.write_doc(manifest, doc)
    typer.secho(f"Imported skills into {destination}", fg=typer.colors.GREEN)
    typer.echo("Registered skills: skills")


@skill_app.command("remove")
def skill_remove(
    path: Annotated[str, typer.Argument(help="Skill path to unregister.")],
    project: ProjectOpt = Path("."),
    file: FileOpt = None,
    package_name: PackageNameOpt = None,
) -> None:
    """Unregister a skill path. Files on disk are left alone."""
    manifest, doc = _open_manifest(project, file, package_name)
    if not edit.remove_entry(doc, "skills", path):
        typer.secho(f"'{edit.normalize(path)}' is not registered.", fg=typer.colors.YELLOW)
        raise typer.Exit(code=1)
    edit.write_doc(manifest, doc)
    typer.secho(f"Unregistered skills: {edit.normalize(path)}", fg=typer.colors.GREEN)


@agent_app.command("import")
def agent_import(
    source: Annotated[Path, typer.Argument(help="Directory containing .agent.md files to copy.")],
    project: ProjectOpt = Path("."),
    file: FileOpt = None,
    package_name: PackageNameOpt = None,
    overwrite: Annotated[
        bool,
        typer.Option("--overwrite", help="Replace existing imported agent files without asking."),
    ] = False,
) -> None:
    """Copy custom agents into this package, then register the agents directory."""
    manifest, doc = _open_manifest(project, file, package_name)
    source = source.resolve()
    if not source.is_dir():
        typer.secho(f"ERROR: agent source directory not found: {source}", fg=typer.colors.RED)
        raise typer.Exit(code=1)

    agent_files = sorted(path for path in source.rglob("*.agent.md") if path.is_file())
    if not agent_files:
        typer.secho(f"ERROR: no .agent.md files found under {source}", fg=typer.colors.RED)
        raise typer.Exit(code=1)

    destination = manifest.parent / "agents"
    planned = [(path, destination / path.relative_to(source)) for path in agent_files]
    conflicts = [target for _, target in planned if target.exists()]
    if conflicts and not overwrite:
        overwrite = typer.confirm(
            f"Import would overwrite {len(conflicts)} existing agent file(s). Overwrite?",
            default=False,
        )
    if conflicts and not overwrite:
        typer.secho(
            "Import cancelled; existing agent files were left unchanged.", fg=typer.colors.YELLOW
        )
        raise typer.Exit(code=1)

    for original, target in planned:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(original, target)

    edit.add_entry(doc, "agents", "agents")
    edit.write_doc(manifest, doc)
    typer.secho(f"Imported {len(agent_files)} agent(s) into {destination}", fg=typer.colors.GREEN)
    typer.echo("Registered agents: agents")


TransportOpt = Annotated[
    str, typer.Option("--transport", "-t", help="stdio, http or sse.")
]
CommandOpt = Annotated[str | None, typer.Option("--command", "-c", help="stdio executable.")]
ArgsOpt = Annotated[
    list[str] | None, typer.Option("--arg", "-a", help="stdio argument. Repeatable, ordered.")
]
UrlOpt = Annotated[str | None, typer.Option("--url", "-u", help="Endpoint URL for http/sse.")]
EnvOpt = Annotated[
    list[str] | None,
    typer.Option("--env", "-e", help="KEY for a user-supplied value, or KEY=VALUE for a literal."),
]
SecretOpt = Annotated[
    list[str] | None, typer.Option("--secret", "-s", help="KEY of a user-supplied secret.")
]
HeaderOpt = Annotated[
    list[str] | None, typer.Option("--header", help="Secret HTTP header name, e.g. Authorization.")
]


@mcp_app.command("add")
def mcp_add(
    name: Annotated[str, typer.Argument(help="Server name.")],
    project: ProjectOpt = Path("."),
    file: FileOpt = None,
    package_name: PackageNameOpt = None,
    transport: TransportOpt = "stdio",
    command: CommandOpt = None,
    arg: ArgsOpt = None,
    cwd: Annotated[str | None, typer.Option("--cwd")] = None,
    url: UrlOpt = None,
    env: EnvOpt = None,
    secret: SecretOpt = None,
    header: HeaderOpt = None,
    description: Annotated[str, typer.Option("--description", "-d")] = "",
    display_name: Annotated[str | None, typer.Option("--display-name")] = None,
) -> None:
    """Create an MCP definition and register it."""
    manifest, doc = _open_manifest(project, file, package_name)
    mcp_dir = edit.default_dir(doc, "mcp", edit.DEFAULT_MCP_DIR)
    target = manifest.parent / mcp_dir / f"{name}.yaml"

    if target.exists():
        typer.secho(
            f"{mcp_dir}/{name}.yaml already exists. Use 'agentpack mcp update'.",
            fg=typer.colors.RED,
        )
        raise typer.Exit(code=1)

    try:
        server = edit.mcp_document(
            name,
            transport=transport,
            description=description,
            display_name=display_name,
            command=command,
            args=list(arg or []),
            cwd=cwd,
            url=url,
            env=list(env or []),
            secret_env=list(secret or []),
            headers=list(header or []),
        )
    except AgentPackError as exc:
        raise _fail(exc) from None

    edit.write_doc(target, server)
    typer.secho(f"Created {mcp_dir}/{name}.yaml", fg=typer.colors.GREEN)

    if edit.covering_entry(doc, "mcp", f"{mcp_dir}/{name}.yaml"):
        typer.echo(f"Already covered by 'mcp: {mcp_dir}'.")
    else:
        edit.add_entry(doc, "mcp", mcp_dir)
        edit.write_doc(manifest, doc)
        typer.secho(f"Registered mcp: {mcp_dir}", fg=typer.colors.GREEN)


@mcp_app.command("update")
def mcp_update(
    name: Annotated[str, typer.Argument(help="Server name.")],
    project: ProjectOpt = Path("."),
    file: FileOpt = None,
    package_name: PackageNameOpt = None,
    transport: Annotated[str | None, typer.Option("--transport", "-t")] = None,
    command: CommandOpt = None,
    arg: ArgsOpt = None,
    cwd: Annotated[str | None, typer.Option("--cwd")] = None,
    url: UrlOpt = None,
    env: EnvOpt = None,
    secret: SecretOpt = None,
    remove_env: Annotated[
        list[str] | None, typer.Option("--remove-env", help="Environment key to drop.")
    ] = None,
    header: HeaderOpt = None,
    description: Annotated[str, typer.Option("--description", "-d")] = "",
    display_name: Annotated[str | None, typer.Option("--display-name")] = None,
) -> None:
    """Change fields of an existing MCP definition, leaving the rest intact."""
    manifest, doc = _open_manifest(project, file, package_name)
    target = _find_mcp_file(manifest, doc, name)

    server = edit.read_doc(target)
    changed = edit.apply_mcp_updates(
        server,
        transport=transport,
        command=command,
        args=list(arg or []),
        cwd=cwd,
        url=url,
        env=list(env or []),
        secret_env=list(secret or []),
        remove_env=list(remove_env or []),
        headers=list(header or []),
        description=description,
        display_name=display_name,
    )
    if not changed:
        typer.secho("No options given — nothing changed.", fg=typer.colors.YELLOW)
        return

    edit.write_doc(target, server)
    typer.secho(f"Updated {target.name}: {', '.join(changed)}", fg=typer.colors.GREEN)


@mcp_app.command("import")
def mcp_import_cmd(
    source: Annotated[Path, typer.Argument(help="JSON file holding one or more MCP servers.")],
    project: ProjectOpt = Path("."),
    file: FileOpt = None,
    package_name: PackageNameOpt = None,
    server_name: Annotated[
        str | None,
        typer.Option(
            "--server", "-s", help="Import only this server, or name a bare server object."
        ),
    ] = None,
    update: Annotated[
        bool, typer.Option("--update", "-u", help="Merge into existing definitions.")
    ] = False,
    overwrite: Annotated[
        bool, typer.Option("--overwrite", help="Replace existing definitions without asking.")
    ] = False,
) -> None:
    """Create or update MCP definitions from a client's JSON config."""
    manifest, doc = _open_manifest(project, file, package_name)
    mcp_dir = edit.default_dir(doc, "mcp", edit.DEFAULT_MCP_DIR)

    try:
        servers = mcp_import.servers_from_json(mcp_import.load_json(source), server_name)
    except AgentPackError as exc:
        raise _fail(exc) from None

    # HTTP MCPB bridges are generated by AgentPack. Drop the legacy producer
    # bundle list when an HTTP definition is refreshed.
    if any(server_doc.get("transport", {}).get("type") == "http" for _, server_doc in servers):
        doc.pop("claudeDesktopMcpb", None)

    registered = False
    for server_name, incoming in servers:
        target = manifest.parent / mcp_dir / f"{server_name}.yaml"

        if target.exists():
            if overwrite:
                edit.write_doc(target, incoming)
                typer.secho(f"Overwrote {mcp_dir}/{server_name}.yaml", fg=typer.colors.GREEN)
                continue
            elif not update:
                if typer.confirm(
                    f"{mcp_dir}/{server_name}.yaml exists. Overwrite?", default=False
                ):
                    edit.write_doc(target, incoming)
                    typer.secho(
                        f"Overwrote {mcp_dir}/{server_name}.yaml", fg=typer.colors.GREEN
                    )
                    continue
                typer.secho(
                    f"{mcp_dir}/{server_name}.yaml exists — pass --update to merge into it.",
                    fg=typer.colors.YELLOW,
                )
                continue
            existing = edit.read_doc(target)
            changed = mcp_import.merge_server(existing, incoming)
            if not changed:
                typer.echo(f"{server_name}: already matches the JSON.")
                continue
            edit.write_doc(target, existing)
            typer.secho(
                f"Updated {mcp_dir}/{server_name}.yaml: {', '.join(changed)}", fg=typer.colors.GREEN
            )
        else:
            edit.write_doc(target, incoming)
            typer.secho(f"Created {mcp_dir}/{server_name}.yaml", fg=typer.colors.GREEN)

        secrets = [
            key
            for section in ("environment", "headers")
            for key, var in (incoming.get(section) or {}).items()
            if var.get("secret")
        ]
        if secrets:
            typer.secho(
                f"  {server_name}: {', '.join(secrets)} declared as user-supplied secrets; "
                "no values were copied.",
                fg=typer.colors.CYAN,
            )

        if not registered and not edit.covering_entry(doc, "mcp", f"{mcp_dir}/{server_name}.yaml"):
            edit.add_entry(doc, "mcp", mcp_dir)
            edit.write_doc(manifest, doc)
            typer.secho(f"Registered mcp: {mcp_dir}", fg=typer.colors.GREEN)
            registered = True


@mcp_app.command("remove")
def mcp_remove(
    name: Annotated[str, typer.Argument(help="Server name.")],
    project: ProjectOpt = Path("."),
    file: FileOpt = None,
    package_name: PackageNameOpt = None,
    keep_file: Annotated[
        bool, typer.Option("--keep-file", help="Unregister only; leave the YAML on disk.")
    ] = False,
) -> None:
    """Remove an MCP definition and any manifest entry pointing at it."""
    manifest, doc = _open_manifest(project, file, package_name)
    target = _find_mcp_file(manifest, doc, name)
    relative = target.relative_to(manifest.parent).as_posix()

    if not keep_file:
        target.unlink()
        typer.secho(f"Deleted {relative}", fg=typer.colors.GREEN)

    if edit.remove_entry(doc, "mcp", relative):
        edit.write_doc(manifest, doc)
        typer.secho(f"Unregistered mcp: {relative}", fg=typer.colors.GREEN)


def _find_mcp_file(manifest: Path, doc, name: str) -> Path:
    """Locate <name>.yaml under any directory the manifest lists for MCP."""
    roots = [edit.entry_path(e) for e in (doc.get("mcp") or [])] or [edit.DEFAULT_MCP_DIR]
    for root in roots:
        candidate = manifest.parent / root
        if candidate.is_file() and candidate.stem == name:
            return candidate
        for suffix in (".yaml", ".yml"):
            hit = candidate / f"{name}{suffix}"
            if hit.is_file():
                return hit
    typer.secho(f"No MCP definition named '{name}' found.", fg=typer.colors.RED)
    raise typer.Exit(code=1)


if __name__ == "__main__":
    main()
