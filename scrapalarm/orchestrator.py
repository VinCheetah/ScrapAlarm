"""Orchestrator: coordinates scraping, state tracking, and notifications."""

from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta
from typing import Any

from rich.console import Console
from rich.logging import RichHandler
from rich.panel import Panel
from rich.table import Table
from rich.text import Text
from rich.live import Live
from rich.layout import Layout

from scrapalarm.config import GlobalConfig, WatcherConfig, load_config
from scrapalarm.notifier import send_notifications
from scrapalarm.scraper import ScrapeResult, scrape
from scrapalarm.state import (
    append_history,
    find_new_items,
    get_pending_items,
    get_watcher_state,
    has_content_changed,
    has_pending_items,
    is_first_check,
    update_watcher_state,
)

logger = logging.getLogger("scrapalarm")
console = Console()


def setup_logging(level: str = "INFO") -> None:
    """Setup logging with Rich handler for beautiful console output."""
    from scrapalarm.config import LOGS_DIR

    log_file = LOGS_DIR / "scrapalarm.log"
    numeric_level = getattr(logging, level.upper(), logging.INFO)

    root_logger = logging.getLogger("scrapalarm")
    root_logger.setLevel(numeric_level)
    root_logger.handlers.clear()

    # File handler (plain text)
    file_formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    file_handler = logging.FileHandler(log_file, encoding="utf-8")
    file_handler.setFormatter(file_formatter)
    file_handler.setLevel(numeric_level)
    root_logger.addHandler(file_handler)

    # Rich console handler
    rich_handler = RichHandler(
        console=console,
        show_time=True,
        show_path=False,
        markup=True,
        rich_tracebacks=True,
        tracebacks_show_locals=False,
    )
    rich_handler.setLevel(numeric_level)
    root_logger.addHandler(rich_handler)

    # Configure APScheduler logger so scheduler errors are visible
    aps_logger = logging.getLogger("apscheduler")
    aps_logger.setLevel(logging.WARNING)
    aps_logger.handlers.clear()
    aps_logger.addHandler(file_handler)
    aps_logger.addHandler(rich_handler)


def _item_display(item: str) -> str:
    """Get display text for an item identifier."""
    if "||" in item:
        return item.split("||", 1)[1]
    return item


def check_watcher(watcher: WatcherConfig, global_config: GlobalConfig) -> ScrapeResult:
    """Run a single check for a watcher and handle notifications.

    Logic for new_items strategy:
    - First check: save all current items as baseline, no notification
    - Subsequent checks: compare with known items, notify only for genuinely NEW items
    - Pending items: re-notify if there are unacknowledged items

    Logic for other strategies:
    - First check: save baseline, no notification (unless notify_on_first_check)
    - Subsequent checks: notify when match AND content hash changed
    """
    logger.info("[bold cyan]▶ Checking watcher:[/] [bold]'%s'[/] @ %s", watcher.name, watcher.url)

    result = scrape(watcher, global_config)

    if not result.success:
        logger.error("[red]✗ Check failed for '%s':[/] %s", watcher.name, result.error)
        append_history(result)
        update_watcher_state(watcher.name, result)
        return result

    first_time = is_first_check(watcher.name)
    content_changed = has_content_changed(watcher.name, result.content_hash)
    notify_on_first = watcher.params.get("notify_on_first_check", False)

    should_notify = False

    if watcher.strategy == "new_items":
        # New-items strategy: detect genuinely new items
        if first_time:
            logger.info(
                "[yellow]◆ First check for '%s'[/] — saving %d items as baseline",
                watcher.name,
                len(result.all_items or []),
            )
        else:
            new = find_new_items(watcher.name, result.all_items or [])
            # Also check for pending (unacknowledged) items to re-notify
            pending = get_pending_items(watcher.name)

            if new:
                result.new_items = [_item_display(i) for i in new]
                result.matched_content = result.new_items
                should_notify = True
                logger.info(
                    "[bold green]✔ %d NEW item(s) detected for '%s':[/] %s",
                    len(new), watcher.name, result.new_items,
                )
            elif pending:
                # Re-notify for pending items that haven't been acknowledged
                result.new_items = [_item_display(i) for i in pending]
                result.matched_content = result.new_items
                should_notify = True
                logger.info(
                    "[bold yellow]⏳ %d PENDING item(s) still unacknowledged for '%s'[/] — re-notifying",
                    len(pending), watcher.name,
                )
            else:
                logger.debug("○ No new items for '%s'", watcher.name)

    elif watcher.strategy == "content_change":
        if content_changed and not first_time:
            should_notify = True
            logger.info("[bold green]✔ Content change detected for '%s'[/]", watcher.name)
        elif first_time:
            logger.info("[yellow]◆ First check for '%s'[/] — saving baseline", watcher.name)

    else:
        # css_selector, keyword, regex
        if result.matched:
            if first_time:
                if notify_on_first:
                    should_notify = True
                    logger.info("[bold green]✔ Match found on first check for '%s'[/]", watcher.name)
                else:
                    logger.info(
                        "[yellow]◆ First check for '%s'[/] — match found, saving baseline: %s",
                        watcher.name, result.matched_content,
                    )
            elif content_changed:
                should_notify = True
                logger.info("[bold green]✔ NEW match detected for '%s':[/] %s", watcher.name, result.matched_content)
            else:
                logger.debug("○ Match found but content unchanged for '%s'", watcher.name)
        else:
            logger.debug("○ No match for '%s'", watcher.name)

    # Send notifications
    notif_results: dict[str, bool] | None = None
    if should_notify:
        logger.info("[bold magenta]🔔 Sending notifications for '%s'…[/]", watcher.name)
        notif_results = send_notifications(result, watcher.notifications, global_config)
        for channel, success in notif_results.items():
            sym = "[green]✔[/]" if success else "[red]✗[/]"
            status = "sent" if success else "failed"
            logger.info("  %s Notification '%s': %s", sym, channel, status)

    # Update state and history
    update_watcher_state(watcher.name, result)
    append_history(result, notif_results)

    return result


def check_all(global_config: GlobalConfig) -> list[ScrapeResult]:
    """Run checks for all enabled watchers."""
    results = []
    enabled_watchers = [w for w in global_config.watchers if w.enabled]

    console.rule("[bold blue]ScrapAlarm — Vérification", style="blue")
    console.print(f"  [dim]Watchers actifs:[/] [bold]{len(enabled_watchers)}[/]")
    console.print()

    for watcher in enabled_watchers:
        result = check_watcher(watcher, global_config)
        results.append(result)
        if len(enabled_watchers) > 1:
            time.sleep(2)

    # Summary
    ok = sum(1 for r in results if r.success)
    detected = sum(1 for r in results if r.new_items or r.matched)

    summary = Table.grid(padding=(0, 2))
    summary.add_column(style="bold")
    summary.add_column()
    summary.add_row("Réussis", f"[green]{ok}[/]/{len(results)}")
    summary.add_row("Détections", f"[yellow]{detected}[/]")
    summary.add_row("Heure", datetime.now().strftime("%H:%M:%S"))

    console.print()
    console.print(Panel(summary, title="[bold]Résumé[/]", border_style="blue", padding=(0, 2)))
    console.rule(style="dim")

    return results


def _safe_check_watcher(watcher: WatcherConfig, global_config: GlobalConfig) -> ScrapeResult | None:
    """Wrapper around check_watcher that catches all exceptions.

    APScheduler swallows job exceptions and logs them to its own logger.
    This wrapper ensures errors are also visible in our logger.
    """
    try:
        return check_watcher(watcher, global_config)
    except Exception as e:
        logger.error(
            "[bold red]✗ Erreur non gérée pour '%s':[/] %s",
            watcher.name, e, exc_info=True,
        )
        return None


def run_scheduler(config_path=None) -> None:
    """Run the scheduler loop using APScheduler."""
    from apscheduler.schedulers.blocking import BlockingScheduler
    from apscheduler.triggers.interval import IntervalTrigger
    from apscheduler.events import EVENT_JOB_ERROR, EVENT_JOB_MISSED

    global_config = load_config(config_path)
    setup_logging(global_config.log_level)

    enabled_watchers = [w for w in global_config.watchers if w.enabled]

    if not enabled_watchers:
        console.print("[bold red]Aucun watcher actif trouvé.[/]")
        return

    # Startup banner
    startup_table = Table(
        title="🚀 ScrapAlarm — Démarrage du scheduler",
        show_lines=False,
        border_style="green",
        header_style="bold green",
        padding=(0, 1),
    )
    startup_table.add_column("Watcher", style="bold")
    startup_table.add_column("Intervalle", style="cyan")
    startup_table.add_column("Prochain check", style="yellow")
    startup_table.add_column("URL", style="blue")

    now = datetime.now()
    for w in enabled_watchers:
        next_run = now + timedelta(minutes=w.interval_minutes)
        startup_table.add_row(
            w.name,
            f"{w.interval_minutes} min",
            next_run.strftime("%H:%M:%S"),
            w.url,
        )

    console.print()
    console.print(startup_table)
    console.print()
    console.print(
        Panel(
            f"[bold]{len(enabled_watchers)}[/] watcher(s) actifs  ·  "
            f"[bold]{len(global_config.notifications)}[/] canal/aux de notification\n"
            f"[dim]Appuyez sur Ctrl+C pour arrêter[/]",
            title="[bold green]Scheduler en cours[/]",
            border_style="green",
        )
    )

    # Configure scheduler with generous misfire tolerance
    # Default misfire_grace_time is 1 second — far too strict.
    # If the system is even slightly delayed, jobs are silently dropped.
    scheduler = BlockingScheduler(
        job_defaults={
            "misfire_grace_time": 3600,
            "max_instances": 1,
            "coalesce": True,
        },
    )

    # Event listener: log job errors and missed jobs visibly
    def _on_scheduler_event(event):
        if hasattr(event, "exception") and event.exception:
            logger.error(
                "[bold red]✗ Erreur scheduler job '%s':[/] %s",
                event.job_id, event.exception,
            )
        if hasattr(event, "scheduled_run_time"):
            logger.warning(
                "[yellow]⚠ Job manqué:[/] '%s' — prévu à %s",
                event.job_id, event.scheduled_run_time,
            )

    scheduler.add_listener(_on_scheduler_event, EVENT_JOB_ERROR | EVENT_JOB_MISSED)

    # Initial check for all watchers
    check_all(global_config)

    # Schedule periodic checks — set next_run_time explicitly
    # to avoid the immediate-fire-at-start behaviour of IntervalTrigger.
    for watcher in enabled_watchers:
        next_run = datetime.now() + timedelta(minutes=watcher.interval_minutes)
        scheduler.add_job(
            _safe_check_watcher,
            trigger=IntervalTrigger(
                minutes=watcher.interval_minutes,
                jitter=30,
            ),
            args=[watcher, global_config],
            id=f"watcher_{watcher.name}",
            name=f"Check '{watcher.name}'",
            next_run_time=next_run,
        )
        logger.info(
            "[dim]📅 Planifié '[bold]%s[/]' toutes les %d min — prochain check ~%s[/]",
            watcher.name, watcher.interval_minutes,
            next_run.strftime("%H:%M:%S"),
        )

    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        console.print("\n[bold yellow]⏹ ScrapAlarm arrêté par l'utilisateur.[/]")
        scheduler.shutdown(wait=False)

