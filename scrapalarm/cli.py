"""CLI interface for ScrapAlarm — built with Click + Rich."""

from __future__ import annotations

import sys
from datetime import datetime, timedelta
from pathlib import Path

import rich_click as click
from rich.align import Align
from rich.columns import Columns
from rich.console import Console
from rich.panel import Panel
from rich.rule import Rule
from rich.table import Table
from rich.text import Text
from rich.tree import Tree

from scrapalarm import __version__
from scrapalarm.config import GlobalConfig, WatcherConfig, load_config, save_config
from scrapalarm.cron import (
    get_cron_entries,
    install_watcher_cron,
    is_cron_installed,
    sync_all_crons,
    uninstall_all_crons,
    uninstall_watcher_cron,
)

console = Console()

# ── rich-click configuration ────────────────────────────────────

click.rich_click.USE_RICH_MARKUP = True
click.rich_click.SHOW_ARGUMENTS = True
click.rich_click.GROUP_ARGUMENTS_OPTIONS = True
click.rich_click.SHOW_METAVARS_COLUMN = True
click.rich_click.APPEND_METAVARS_HELP = True
click.rich_click.MAX_WIDTH = 88
click.rich_click.STYLE_HELPTEXT = ""
click.rich_click.STYLE_COMMANDS_TABLE_COLUMN_WIDTH_RATIO = (1, 2)
click.rich_click.ERRORS_SUGGESTION = (
    "Essayez [bold]'scrapalarm --help'[/] pour plus d'informations."
)
click.rich_click.COMMAND_GROUPS = {
    "scrapalarm": [
        {
            "name": "🔍 Surveillance",
            "commands": ["run", "check", "checkall", "test"],
        },
        {
            "name": "📋 Gestion",
            "commands": ["list", "status", "pending", "ack", "toggle"],
        },
        {
            "name": "🛠 Utilitaires",
            "commands": ["cron", "history", "simulate", "reset", "test-notif"],
        },
    ],
}


def _load_cfg(config: str | None) -> GlobalConfig:
    """Load config, showing a Rich error on failure."""
    try:
        path = Path(config) if config else None
        return load_config(path)
    except FileNotFoundError as e:
        console.print(f"[bold red]Erreur:[/] {e}")
        raise SystemExit(1)


# ── helpers ──────────────────────────────────────────────────────


def _notif_tag(notif_name: str, cfg: GlobalConfig) -> str:
    """Formatted tag string for a notification channel."""
    nc = cfg.notifications.get(notif_name)
    if nc is None:
        return f"[dim strikethrough]{notif_name}[/]"
    icon = "●" if nc.enabled else "○"
    color = "green" if nc.enabled else "dim"
    return f"[{color}]{icon} {notif_name}[/] [dim]({nc.type})[/]"


def _status_badge(enabled: bool) -> str:
    return "[bold green]ON[/]" if enabled else "[bold red]OFF[/]"


def _strategy_color(strategy: str) -> str:
    colors = {
        "new_items": "cyan",
        "css_selector": "yellow",
        "keyword": "magenta",
        "regex": "blue",
        "content_change": "green",
    }
    return colors.get(strategy, "white")


def _watcher_panel(w: WatcherConfig, cfg: GlobalConfig) -> Panel:
    """Build a Rich panel for a watcher."""
    sc = _strategy_color(w.strategy)

    info = Table.grid(padding=(0, 2))
    info.add_column(style="dim", width=14)
    info.add_column()

    info.add_row("URL", f"[blue underline]{w.url}[/]")
    info.add_row("Stratégie", f"[{sc}]{w.strategy}[/]")
    info.add_row("Fréquence", f"toutes les [cyan]{w.interval_minutes}[/] min")
    info.add_row("Statut", "[bold green]Actif[/]" if w.enabled else "[bold red]Inactif[/]")

    if w.description:
        info.add_row("Description", f"[italic]{w.description}[/]")

    # Strategy params
    params_of_interest = {
        k: v for k, v in w.params.items()
        if k in ("css_selector", "keywords", "regex_pattern", "text_contains",
                  "text_excludes", "parser", "keyword_mode", "category_filter")
    }
    if params_of_interest:
        params_str = "\n".join(f"[dim]{k}:[/] {v}" for k, v in params_of_interest.items())
        info.add_row("Paramètres", params_str)

    # Notifications
    notif_tags = "  ".join(_notif_tag(n, cfg) for n in w.notifications)
    info.add_row("Notifications", notif_tags)

    border = "green" if w.enabled else "red"
    return Panel(
        info,
        title=f"[bold]{w.name}[/]  {_status_badge(w.enabled)}",
        border_style=border,
        padding=(0, 1),
    )


def _show_result(result, cfg: GlobalConfig) -> None:
    """Display a ScrapeResult with Rich."""
    from scrapalarm.scraper import ScrapeResult

    if not result.success:
        console.print(Panel(
            f"[red]Erreur:[/] {result.error}",
            title=f"[bold red]✗ {result.watcher_name}[/]",
            border_style="red",
        ))
        return

    info = Table.grid(padding=(0, 2))
    info.add_column(style="dim", width=14)
    info.add_column()

    info.add_row("URL", f"[blue underline]{result.url}[/]")
    info.add_row("Date", result.timestamp.strftime("%d/%m/%Y %H:%M:%S"))
    info.add_row("Hash", f"[dim]{(result.content_hash or '-')[:16]}…[/]")

    if result.new_items:
        items_str = "\n".join(f"  [green]•[/] {item[:150]}" for item in result.new_items)
        info.add_row(f"🆕 Nouveau ({len(result.new_items)})", items_str)
    elif result.matched and result.matched_content:
        items_str = "\n".join(f"  [yellow]•[/] {item[:150]}" for item in result.matched_content[:8])
        info.add_row(f"✔ Détecté ({len(result.matched_content)})", items_str)
    else:
        info.add_row("Résultat", "[dim]○ Rien de nouveau détecté[/]")

    if result.parsed_data:
        info.add_row("Données", f"[cyan]{len(result.parsed_data)} éléments parsés[/]")

    title_style = "bold green" if result.new_items else ("bold yellow" if result.matched else "bold")
    icon = "🆕" if result.new_items else ("✔" if result.matched else "○")

    console.print(Panel(
        info,
        title=f"[{title_style}]{icon} {result.watcher_name}[/]",
        border_style="green" if result.new_items else ("yellow" if result.matched else "dim"),
        padding=(0, 1),
    ))

    # Show parsed data table
    if result.parsed_data:
        _show_parsed_table(result.parsed_data, result.watcher_name)


def _show_parsed_table(parsed_data: list[dict], watcher_name: str) -> None:
    """Display parsed data as a Rich table."""
    if not parsed_data:
        return

    columns = list(parsed_data[0].keys())

    table = Table(
        title=f"Données parsées — {watcher_name}",
        show_lines=True,
        header_style="bold cyan",
        border_style="cyan",
    )

    # Style status column
    for col in columns:
        max_width = 40 if col in ("description", "url") else 25
        table.add_column(col.capitalize(), max_width=max_width, overflow="ellipsis")

    for item in parsed_data[:20]:
        row = []
        for col in columns:
            val = str(item.get(col, ""))
            # Color status
            if col == "status":
                if "disponible" in val.lower() and "in" not in val.lower() and "incertain" not in val.lower():
                    val = f"[green]{val}[/]"
                elif val.lower() in ("indisponible", "victime de son succès", "épuisé", "rupture"):
                    val = f"[red]{val}[/]"
                elif "incertain" in val.lower():
                    val = f"[yellow]{val}[/]"
            if col == "category":
                val = f"[cyan]{val}[/]"
            row.append(val)
        table.add_row(*row)

    console.print(table)


def _show_banner() -> None:
    """Display the ScrapAlarm branded banner."""
    title = Text()
    title.append("🔔 Scrap", style="bold red")
    title.append("Alarm", style="bold yellow")
    title.append(f"  v{__version__}", style="dim")
    subtitle = Text("Surveillance web intelligente", style="dim italic")
    content = Align.center(title)
    console.print(
        Panel(
            content,
            subtitle=subtitle,
            border_style="bright_red",
            padding=(1, 4),
            width=min(console.width, 54),
        )
    )


# ── CLI Commands ─────────────────────────────────────────────────


@click.group(invoke_without_command=True)
@click.option("--config", "-c", default=None, help="Chemin vers watchers.yaml")
@click.version_option(
    version=__version__,
    prog_name="ScrapAlarm",
    message="%(prog)s v%(version)s",
)
@click.pass_context
def main(ctx, config):
    """[bold red]Scrap[/bold red][bold yellow]Alarm[/bold yellow] — Surveillance web intelligente.

    Système de monitoring web avec détection d'éléments,
    alertes multi-canaux et validation utilisateur.
    """
    ctx.ensure_object(dict)
    ctx.obj["config_path"] = config
    if ctx.invoked_subcommand is None:
        _show_banner()
        console.print()
        click.echo(ctx.get_help())


@main.command("list")
@click.pass_context
def list_watchers(ctx):
    """Afficher tous les [bold]watchers[/bold] et leurs notifications."""
    cfg = _load_cfg(ctx.obj["config_path"])

    if not cfg.watchers:
        console.print("[dim]Aucun watcher configuré.[/]")
        return

    # Global notifications summary
    if cfg.notifications:
        notif_table = Table(
            title="📡 Canaux de notification",
            show_lines=False,
            border_style="blue",
            header_style="bold blue",
        )
        notif_table.add_column("Canal", style="bold")
        notif_table.add_column("Type", style="dim")
        notif_table.add_column("Statut", width=6)
        notif_table.add_column("Paramètres", style="dim", max_width=50)

        for name, nc in cfg.notifications.items():
            status = "[green]●[/]" if nc.enabled else "[red]○[/]"
            params_str = ", ".join(f"{k}={v}" for k, v in list(nc.params.items())[:3])
            notif_table.add_row(name, nc.type, status, params_str)

        console.print(notif_table)
        console.print()

    # Watchers
    console.print(f"[bold]👁 {len(cfg.watchers)} watcher(s) configuré(s)[/]\n")
    for w in cfg.watchers:
        console.print(_watcher_panel(w, cfg))


@main.command("check")
@click.argument("name")
@click.option("--quiet", "-q", is_flag=True, help="Mode silencieux (pour cron)")
@click.pass_context
def check_one(ctx, name, quiet):
    """Vérifier un [bold]watcher[/bold] spécifique."""
    cfg = _load_cfg(ctx.obj["config_path"])
    from scrapalarm.orchestrator import setup_logging, check_watcher

    setup_logging("WARNING" if quiet else cfg.log_level)
    watcher = next((w for w in cfg.watchers if w.name == name), None)
    if not watcher:
        if not quiet:
            console.print(f"[bold red]Watcher '{name}' introuvable.[/]")
            console.print(f"[dim]Watchers disponibles: {', '.join(w.name for w in cfg.watchers)}[/]")
        return

    if not quiet:
        with console.status(f"[bold cyan]Vérification de '{name}'…[/]"):
            result = check_watcher(watcher, cfg)
        _show_result(result, cfg)
    else:
        check_watcher(watcher, cfg)


@main.command("checkall")
@click.option("--quiet", "-q", is_flag=True, help="Mode silencieux (pour cron)")
@click.pass_context
def check_all_cmd(ctx, quiet):
    """Vérifier [bold]tous[/bold] les watchers actifs."""
    cfg = _load_cfg(ctx.obj["config_path"])
    from scrapalarm.orchestrator import setup_logging, check_all

    setup_logging("WARNING" if quiet else cfg.log_level)
    enabled = [w for w in cfg.watchers if w.enabled]

    if not quiet:
        console.print(f"\n[bold]▶ Vérification de {len(enabled)} watcher(s)…[/]\n")

    results = check_all(cfg)

    if not quiet:
        console.print()
        for result in results:
            _show_result(result, cfg)


@main.command("test")
@click.argument("name")
@click.pass_context
def test_watcher(ctx, name):
    """Tester un watcher [dim](scrape sans notification ni sauvegarde)[/dim]."""
    cfg = _load_cfg(ctx.obj["config_path"])
    from scrapalarm.scraper import scrape

    watcher = next((w for w in cfg.watchers if w.name == name), None)
    if not watcher:
        console.print(f"[bold red]Watcher '{name}' introuvable.[/]")
        return

    console.print(f"[bold cyan]Test de '{name}'[/] [dim](sans notification ni sauvegarde d'état)[/]\n")

    with console.status(f"[bold cyan]Scraping de {watcher.url}…[/]"):
        result = scrape(watcher, cfg)

    _show_result(result, cfg)


@main.command("test-notif")
@click.argument("channel_name")
@click.pass_context
def test_notification(ctx, channel_name):
    """Tester un canal de [bold]notification[/bold]."""
    cfg = _load_cfg(ctx.obj["config_path"])
    from scrapalarm.notifier import send_test_notification as _test_notif

    nc = cfg.notifications.get(channel_name)
    if nc is None:
        console.print(f"[bold red]Canal '{channel_name}' introuvable.[/]")
        console.print(f"[dim]Canaux disponibles: {', '.join(cfg.notifications.keys())}[/]")
        return

    console.print(f"[bold cyan]Test du canal '{channel_name}'[/] [dim]({nc.type})[/]\n")

    with console.status(f"[bold cyan]Envoi du test…[/]"):
        success = _test_notif(channel_name, cfg)

    if success:
        console.print(f"[bold green]✔ Notification test envoyée avec succès ![/]")
    else:
        console.print(f"[bold red]✗ Échec de l'envoi de la notification test.[/]")


@main.command("toggle")
@click.argument("name")
@click.pass_context
def toggle_watcher(ctx, name):
    """[green]Activer[/green]/[red]désactiver[/red] un watcher (et son cron)."""
    cfg = _load_cfg(ctx.obj["config_path"])

    watcher = next((w for w in cfg.watchers if w.name == name), None)
    if not watcher:
        console.print(f"[bold red]Watcher '{name}' introuvable.[/]")
        return

    watcher.enabled = not watcher.enabled
    save_config(cfg)

    status = _status_badge(watcher.enabled)
    console.print(f"[bold]{name}[/] → {status}")

    # Sync cron for this watcher
    config_path = ctx.obj["config_path"]
    if watcher.enabled:
        if install_watcher_cron(watcher.name, watcher.interval_minutes, config_path):
            console.print(
                f"  [green]✔[/] Cron installé (toutes les {watcher.interval_minutes} min)"
            )
        else:
            console.print("  [red]✗[/] Échec de l'installation cron")
    else:
        if uninstall_watcher_cron(watcher.name):
            console.print("  [green]✔[/] Cron retiré")
        else:
            console.print("  [red]✗[/] Échec de la suppression cron")


@main.command("history")
@click.argument("name", required=False)
@click.option("--limit", "-n", default=20, help="Nombre d'entrées à afficher")
@click.option("--matches", "-m", is_flag=True, help="Matches uniquement")
@click.option("--new", is_flag=True, help="Nouveaux éléments uniquement")
@click.pass_context
def show_history(ctx, name, limit, matches, new):
    """Afficher l'[bold]historique[/bold] des vérifications."""
    from scrapalarm.state import get_history

    entries = get_history(
        watcher_name=name,
        limit=limit,
        only_matches=matches,
        only_new=new,
    )

    if not entries:
        console.print("[dim]Aucun historique trouvé.[/]")
        return

    table = Table(
        title=f"Historique{' — ' + name if name else ''}",
        show_lines=False,
        header_style="bold",
        border_style="blue",
    )
    table.add_column("Date", style="dim", width=19)
    table.add_column("Watcher", style="bold")
    table.add_column("Statut", width=8)
    table.add_column("Détails", max_width=60)

    for entry in entries:
        ts = entry.get("timestamp", "?")[:19].replace("T", " ")
        wname = entry.get("watcher_name", "?")
        success = entry.get("success", False)
        new_items = entry.get("new_items")

        if not success:
            status = "[red]✗[/]"
            details = entry.get("error", "")[:60]
        elif new_items:
            status = "[green]🆕[/]"
            details = f"{len(new_items)} nouveau(x): " + ", ".join(new_items[:3])
            details = details[:60]
        elif entry.get("matched"):
            status = "[yellow]✔[/]"
            mc = entry.get("matched_content", [])
            details = ", ".join(mc[:3])[:60] if mc else ""
        else:
            status = "[dim]○[/]"
            details = ""

        table.add_row(ts, wname, status, details)

    console.print(table)


@main.command("status")
@click.pass_context
def show_status(ctx):
    """État actuel, fréquence et cron de chaque watcher."""
    cfg = _load_cfg(ctx.obj["config_path"])
    from scrapalarm.state import get_pending_items, get_watcher_state

    cron_entries = get_cron_entries()

    table = Table(
        title="État des watchers",
        show_lines=True,
        header_style="bold",
        border_style="blue",
    )
    table.add_column("Watcher", style="bold")
    table.add_column("Actif", width=6)
    table.add_column("Fréquence", width=10)
    table.add_column("Cron", width=6)
    table.add_column("Dernier check", width=19)
    table.add_column("Match", width=6)
    table.add_column("En attente", width=10)
    table.add_column("Dernier résultat", max_width=45)

    for w in cfg.watchers:
        state = get_watcher_state(w.name)
        active = _status_badge(w.enabled)
        freq = f"[cyan]{w.interval_minutes} min[/]"
        cron_ok = "[green]✔[/]" if w.name in cron_entries else "[red]✗[/]"

        if state is None:
            table.add_row(
                w.name, active, freq, cron_ok,
                "[dim]jamais[/]", "-", "-", "[dim]—[/]",
            )
            continue

        last_check = state.get("last_check", "?")[:19].replace("T", " ")
        last_matched = state.get("last_matched", False)
        match_str = "[green]✔[/]" if last_matched else "[dim]○[/]"

        pending = get_pending_items(w.name)
        pending_str = f"[bold red]{len(pending)}[/]" if pending else "[green]0[/]"

        last_new = state.get("last_new_items")
        last_err = state.get("last_error")
        if last_err:
            detail = f"[red]{last_err[:45]}[/]"
        elif last_new:
            detail = f"[green]🆕 {len(last_new)} nouveau(x)[/]"
        elif last_matched:
            mc = state.get("last_matched_content", [])
            detail = ", ".join(mc[:2])[:45] if mc else "match"
        else:
            detail = "[dim]RAS[/]"

        table.add_row(
            w.name, active, freq, cron_ok,
            last_check, match_str, pending_str, detail,
        )

    console.print(table)


@main.command("pending")
@click.argument("name", required=False)
@click.pass_context
def show_pending(ctx, name):
    """Afficher les éléments [bold yellow]en attente[/bold yellow] de validation."""
    cfg = _load_cfg(ctx.obj["config_path"])
    from scrapalarm.state import get_pending_items, get_watcher_state

    watchers = cfg.watchers
    if name:
        watchers = [w for w in watchers if w.name == name]
        if not watchers:
            console.print(f"[bold red]Watcher '{name}' introuvable.[/]")
            return

    total_pending = 0
    for w in watchers:
        pending = get_pending_items(w.name)
        if not pending:
            continue

        total_pending += len(pending)
        state = get_watcher_state(w.name)
        since = state.get("pending_since", "?") if state else "?"

        items_display = []
        for item in pending:
            display = item.split("||", 1)[1] if "||" in item else item
            items_display.append(display)

        table = Table.grid(padding=(0, 2))
        table.add_column(style="dim", width=14)
        table.add_column()
        table.add_row("Watcher", f"[bold]{w.name}[/]")
        table.add_row("En attente", f"[bold yellow]{len(pending)}[/] élément(s)")
        table.add_row("Depuis", f"[dim]{since[:19] if since != '?' else '?'}[/]")
        table.add_row("Éléments", "\n".join(f"  [yellow]•[/] {d[:120]}" for d in items_display))

        console.print(Panel(
            table,
            title=f"[bold yellow]⏳ {w.name} — En attente de validation[/]",
            border_style="yellow",
            padding=(0, 1),
        ))

    if total_pending == 0:
        console.print("[green]✔ Aucun élément en attente de validation.[/]")
    else:
        console.print(
            f"\n[dim]Utilisez[/] [bold]scrapalarm ack <watcher>[/] [dim]pour valider les éléments.[/]"
        )


@main.command("ack")
@click.argument("name")
@click.pass_context
def acknowledge(ctx, name):
    """[green]Valider[/green] les éléments en attente (marquer comme vus)."""
    from scrapalarm.state import acknowledge_items, get_pending_items

    pending = get_pending_items(name)
    if not pending:
        console.print(f"[green]✔ Aucun élément en attente pour '{name}'.[/]")
        return

    # Show what will be acknowledged
    console.print(f"[bold]Éléments à valider pour '{name}':[/]")
    for item in pending:
        display = item.split("||", 1)[1] if "||" in item else item
        console.print(f"  [yellow]•[/] {display[:120]}")

    console.print()
    confirmed = click.confirm(f"Valider {len(pending)} élément(s) comme vus ?", default=True)
    if not confirmed:
        console.print("[dim]Annulé.[/]")
        return

    acknowledged = acknowledge_items(name)
    console.print(
        Panel(
            f"[bold green]✔ {len(acknowledged)} élément(s) validé(s) pour '{name}'[/]\n"
            f"[dim]Les alertes pour ces éléments ne seront plus envoyées.[/]",
            border_style="green",
        )
    )


@main.command("simulate")
@click.argument("name")
@click.option("--count", "-n", default=2, help="Nombre d'items à supprimer")
@click.pass_context
def simulate_new_items(ctx, name, count):
    """Simuler l'apparition de nouveaux items [dim](supprime des items connus)[/dim]."""
    from scrapalarm.state import get_known_items, remove_items_from_state

    known = get_known_items(name)
    if not known:
        console.print(f"[bold red]Aucun item connu pour '{name}'. Lancez d'abord un check.[/]")
        return

    console.print(f"[bold]{name}[/] — {len(known)} items connus actuellement\n")

    # Show items that will be removed
    known_list = sorted(known)
    to_remove_display = known_list[-count:]
    console.print(f"[bold yellow]Items qui seront supprimés (simulation):[/]")
    for item in to_remove_display:
        display = item.split("||", 1)[1] if "||" in item else item
        console.print(f"  [red]✗[/] {display[:120]}")

    console.print()
    confirmed = click.confirm(f"Supprimer {min(count, len(known))} item(s) pour simuler des nouveautés ?", default=True)
    if not confirmed:
        console.print("[dim]Annulé.[/]")
        return

    removed = remove_items_from_state(name, count=count)

    console.print(
        Panel(
            f"[bold green]✔ {len(removed)} item(s) supprimé(s) de l'historique de '{name}'[/]\n"
            f"[dim]Au prochain check, ces items seront détectés comme nouveaux.[/]",
            border_style="green",
        )
    )


@main.command("reset")
@click.argument("name", required=False)
@click.option("--history", "clear_hist", is_flag=True, help="Supprimer aussi l'historique")
@click.confirmation_option(prompt="Confirmer la réinitialisation ?")
@click.pass_context
def reset_state(ctx, name, clear_hist):
    """[bold red]Réinitialiser[/bold red] l'état d'un watcher (ou tous)."""
    from scrapalarm.state import clear_state, clear_history

    clear_state(name)
    target = name or "tous les watchers"
    console.print(f"[bold green]✔[/] État réinitialisé pour: [bold]{target}[/]")

    if clear_hist:
        clear_history()
        console.print("[bold green]✔[/] Historique supprimé.")


@main.command("run")
@click.pass_context
def run_scheduler(ctx):
    """Lancer le [bold green]scheduler[/bold green] en continu."""
    cfg = _load_cfg(ctx.obj["config_path"])
    from scrapalarm.orchestrator import run_scheduler as _run

    _run(Path(ctx.obj["config_path"]) if ctx.obj["config_path"] else None)


# ── Cron ─────────────────────────────────────────────────────────


@main.command("cron")
@click.argument("action", type=click.Choice(["install", "uninstall", "status"]))
@click.pass_context
def cron_cmd(ctx, action):
    """Gérer le [bold cyan]cron[/bold cyan] (une entrée par watcher).

    \b
    Actions:
      install    Installer/synchroniser les tâches cron de chaque watcher actif
      uninstall  Supprimer toutes les tâches cron ScrapAlarm
      status     Afficher l'état cron de chaque watcher
    """
    config_path = ctx.obj["config_path"]

    if action == "status":
        cfg = _load_cfg(config_path)
        cron_entries = get_cron_entries()

        if not cron_entries and not cfg.watchers:
            console.print("[yellow]Aucune tâche cron ScrapAlarm installée.[/]")
            return

        table = Table(
            title="Cron ScrapAlarm",
            show_lines=False,
            header_style="bold",
            border_style="blue",
        )
        table.add_column("Watcher", style="bold")
        table.add_column("Actif", width=6)
        table.add_column("Fréquence", width=10)
        table.add_column("Cron", width=6)
        table.add_column("Entrée cron", style="dim", max_width=60)

        for w in cfg.watchers:
            active = _status_badge(w.enabled)
            freq = f"[cyan]{w.interval_minutes} min[/]"
            entry = cron_entries.get(w.name, "")
            cron_ok = "[green]✔[/]" if entry else "[red]✗[/]"
            table.add_row(w.name, active, freq, cron_ok, entry or "—")

        # Orphan cron entries (watcher removed from config)
        watcher_names = {w.name for w in cfg.watchers}
        for name, entry in cron_entries.items():
            if name not in watcher_names:
                table.add_row(
                    f"[dim strikethrough]{name}[/]",
                    "[dim]?[/]", "?", "[yellow]⚠[/]",
                    f"[yellow]{entry}[/] (orphelin)",
                )

        console.print(table)
        return

    if action == "uninstall":
        if uninstall_all_crons():
            console.print("[bold green]✔ Toutes les tâches cron ScrapAlarm supprimées.[/]")
        else:
            console.print("[bold red]✗ Erreur lors de la suppression des tâches cron.[/]")
        return

    # action == "install"
    cfg = _load_cfg(config_path)
    if not cfg.watchers:
        console.print("[bold red]Aucun watcher configuré.[/]")
        return

    results = sync_all_crons(cfg.watchers, config_path)
    installed = [name for name, ok in results.items() if ok]
    removed = [name for name, ok in results.items() if not ok]

    table = Table(
        title="Cron ScrapAlarm — Synchronisation",
        show_lines=False,
        header_style="bold",
        border_style="green",
    )
    table.add_column("Watcher", style="bold")
    table.add_column("Fréquence", style="cyan")
    table.add_column("Cron")

    for w in cfg.watchers:
        freq = f"{w.interval_minutes} min"
        if w.name in installed:
            cron_str = "[green]✔ installé[/]"
        else:
            cron_str = "[dim]✗ désactivé[/]"
        table.add_row(w.name, freq, cron_str)

    console.print(table)
    console.print(
        f"\n[bold]{len(installed)}[/] tâche(s) cron installée(s), "
        f"[bold]{len(removed)}[/] désactivée(s)."
    )
    console.print("[dim]Vérifiez avec:[/] [bold]crontab -l[/]")


if __name__ == "__main__":
    main()
