"""Command-line interface."""

import argparse
import getpass
import os
import sys
from pathlib import Path

from fleetslice import automation, config, engine, fleet, print_queue
from fleetslice.automation import candidate_urls, connect
from fleetslice.connectors import CONNECTORS, Filament, PrinterError

# Kind -> (environment variable, prompt). Secrets are never taken from the command line.
SECRETS = {
    "octoprint": ("FLEETSLICE_API_KEY", "OctoPrint API key: "),
    "prusalink": ("FLEETSLICE_PASSWORD", "PrusaLink password: "),
    "bambu": ("FLEETSLICE_ACCESS_CODE", "Bambu Lab LAN access code: "),
}

__all__ = ["candidate_urls", "main", "parser"]


def read_secret(kind: str) -> str | None:
    if kind not in SECRETS:
        return None
    variable, prompt = SECRETS[kind]
    try:
        secret = (os.environ.get(variable) or getpass.getpass(prompt)).strip()
    except EOFError:
        secret = ""
    if not secret:
        raise PrinterError(f"set {variable} or type it when asked")
    return secret


def add(
    name: str,
    address: str,
    kind: str,
    username: str | None,
    serial: str | None = None,
    model: str | None = None,
) -> None:
    candidate_urls(address, kind)  # reject a bad address before asking for the secret
    if kind == "bambu" and not (serial and model):
        raise PrinterError("a Bambu Lab printer also needs --serial and --model")
    printer = automation.add_printer(
        name, address, kind, username=username, secret=read_secret(kind),
        serial=serial, model=model,
    )
    print(f"Saved {name} ({printer.url})")


def show_status(name: str) -> None:
    status = connect(name).status()
    print(f"State: {status.state}")
    if status.filename:
        print(f"File:  {status.filename} ({status.progress:.0%})")
    if status.remaining is not None:
        print(f"Left:  {duration(status.remaining)}")
    for heater in status.temperatures:
        print(f"{heater.name:<4} {heater.actual:6.1f} / {heater.target:.0f} °C")


def duration(seconds: float) -> str:
    minutes = round(seconds / 60)
    return f"{minutes // 60}h {minutes % 60:02d}m"


def show_fleet() -> None:
    state = print_queue.PrintQueue().read()
    for name, seen in fleet.Fleet().poll().items():
        printer = seen.printer
        nozzles = "/".join(f"{n:g}" for n in printer.nozzles) or "?"
        line = f"{name}\t{seen.state}\t{printer.model or '?'}\t{nozzles} mm"
        line += f"\tauto-start {'on' if printer.auto_start else 'off'}"
        mark = state.beds.get(name)
        line += "\tbed marked clear" if mark and mark.fresh() else ""
        if seen.status and seen.status.remaining is not None:
            line += f"\t{duration(seen.status.remaining)} left"
        print(line)
        if seen.error:
            print(f"  {seen.error}")
        for head, held in enumerate(seen.filaments, 1):
            print(f"  toolhead {head}: {held.material or 'empty or unknown'} {held.colour or ''}")


def toolheads(items: list[str]) -> dict[int, Filament]:
    """Parse N=MATERIAL[:#RRGGBB] options; N counts from 1 and "none" means empty."""
    found = {}
    for item in items:
        number, equals, rest = item.partition("=")
        material, _, colour = rest.partition(":")
        if not (equals and number.isdigit() and 1 <= int(number) <= 16 and material):
            raise ValueError(f"expected N=MATERIAL[:#RRGGBB], not {item!r}")
        empty = material.lower() == "none"
        found[int(number) - 1] = Filament() if empty else Filament(material, colour or None)
    return found


def set_printer(args: argparse.Namespace) -> None:
    printer = config.load().get(args.name)
    if printer is None:
        raise PrinterError(f"no printer called {args.name}; see 'fleetslice list'")
    changes: dict[str, object] = {}
    if args.model:
        changes["model"] = args.model
    if args.nozzle:
        changes["nozzles"] = tuple(args.nozzle)
    if args.material:
        entered = toolheads(args.material)
        size = max(len(printer.filaments), max(entered) + 1)
        old = printer.filaments + (None,) * (size - len(printer.filaments))
        changes["filaments"] = tuple(entered.get(i, item) for i, item in enumerate(old))
    if args.auto_start:
        changes["auto_start"] = args.auto_start == "on"
    if args.auto_start == "on":  # an earlier mark was not made with this in mind
        print_queue.PrintQueue().unmark_bed(args.name)
    config.update(args.name, **changes)
    print(f"Saved {args.name}.")
    if args.auto_start == "on":
        print("Queued prints may now start by themselves here, each after 'bed-clear'.")


def queue_command(args: argparse.Namespace) -> None:
    queue = print_queue.PrintQueue()
    match args.action:
        case "add":
            materials = {i: f.material for i, f in toolheads(args.material).items()}
            job = queue.add(
                args.file,
                copies=args.copies,
                priority=args.priority,
                model=args.model,
                nozzle=args.nozzle,
                materials={i: m for i, m in materials.items() if m},
                match_colour=args.match_colour,
            )
            needs = ", ".join(f"T{t.index} {t.material}" for t in job.tools)
            print(f"Queued {job.id}: {job.name} x{job.copies} for {job.model} ({needs})")
        case "list":
            state = queue.read()
            if state.warning:
                print(f"warning: {state.warning}", file=sys.stderr)
            for job in state.ordered():
                held = f"\theld: {job.held}" if job.held else ""
                print(f"{job.id}\t{job.name}\t{job.done}/{job.copies} done"
                      f"\tpriority {job.priority}{held}")
                for run in state.runs:
                    if run.job_id == job.id:
                        print(f"  run {run.id}\t{run.printer}\t{run.state}\t{run.message}")
        case "history":
            for run in queue.read().history:
                print(f"{run.id}\t{run.job_name}\t{run.printer}\t{run.state}\t{run.message}")
        case "remove":
            queue.remove(args.id)
        case "retry":
            queue.retry(args.id)
        case "resolve":
            queue.resolve(args.id, args.outcome)


def dispatch(args: argparse.Namespace) -> None:
    def report(message: str) -> None:
        print(message, flush=True)

    with print_queue.Dispatcher(on_event=report) as dispatcher:
        if args.once:
            dispatcher.tick()
            dispatcher.wait()
            dispatcher.tick()  # start what was just staged, where that is allowed
            return
        print("Dispatching. Prints start only with auto-start on and a clear bed. Ctrl+C stops.")
        try:
            dispatcher.run(interval=args.interval)
        except KeyboardInterrupt:
            print("Stopping; waiting for transfers under way.")


def add_fleet_commands(commands: argparse._SubParsersAction) -> None:
    commands.add_parser("fleet", help="show every printer")

    set_cmd = commands.add_parser("set", help="describe a printer and allow auto-start")
    set_cmd.add_argument("name")
    set_cmd.add_argument("--model", help='as the slicer names it, e.g. "Snapmaker U1"')
    set_cmd.add_argument("--nozzle", type=float, action="append", help="mm; once, or per toolhead")
    set_cmd.add_argument("--material", action="append", default=[], metavar="N=TYPE[:#RRGGBB]")
    set_cmd.add_argument("--auto-start", choices=("on", "off"))

    bed_cmd = commands.add_parser("bed-clear", help="say that a printer's bed is empty")
    bed_cmd.add_argument("name")

    for action in ("pause", "resume", "cancel"):
        commands.add_parser(action, help=f"{action} the current print").add_argument("name")

    queue_cmd = commands.add_parser("queue", help="manage the print queue")
    actions = queue_cmd.add_subparsers(dest="action", required=True)
    add_job = actions.add_parser("add")
    add_job.add_argument("file", type=Path)
    add_job.add_argument("--copies", type=int, default=1)
    add_job.add_argument("--priority", type=int, default=0, help="higher goes first")
    add_job.add_argument("--model")
    add_job.add_argument("--nozzle", type=float)
    add_job.add_argument("--material", action="append", default=[], metavar="N=TYPE")
    add_job.add_argument("--match-colour", action="store_true")
    actions.add_parser("list")
    actions.add_parser("history")
    actions.add_parser("remove").add_argument("id")
    actions.add_parser("retry").add_argument("id")
    resolve = actions.add_parser("resolve", help="say how a run ended")
    resolve.add_argument("id")
    resolve.add_argument("outcome", choices=("done", "failed", "retry"))

    run_cmd = commands.add_parser("dispatch", help="work through the queue")
    run_cmd.add_argument("--once", action="store_true", help="look once, then stop")
    run_cmd.add_argument("--interval", type=float, default=10.0, help="seconds between checks")


def watch(args: argparse.Namespace) -> None:
    watcher = automation.Watcher(
        args.folder,
        args.name,
        connect(args.name),
        settle=args.settle,
        include_existing=args.existing,
    )
    print(f"Watching {watcher.folder}. Nothing will be printed. Ctrl+C stops.", flush=True)

    def report(event: automation.WatchEvent) -> None:
        stream = sys.stdout if event.kind in ("uploaded", "skipped") else sys.stderr
        print(f"{event.path.name}: {event.message}", file=stream, flush=True)

    try:
        automation.watch(watcher, report, interval=args.interval)
    except KeyboardInterrupt:
        print("Stopped.")


def slice_files(args: argparse.Namespace) -> bool:
    overrides = {}
    for item in args.set:
        key, equals, value = item.partition("=")
        if not (key and equals):
            raise engine.EngineError(f"--set needs key=value, not {item!r}")
        overrides[key] = value
    settings = automation.SliceSettings(
        machine=args.printer,
        process=args.process,
        filaments=tuple(args.filament or [automation.U1_FILAMENT]),
        toolhead=args.toolhead,
        plate=args.plate,
        overrides=overrides,
    )
    models = automation.find_models(args.models)
    if not models:
        raise engine.EngineError("no STL files found")

    def report(result: automation.SliceResult) -> None:
        if result.error:
            print(f"{result.model.name}: {result.error}", file=sys.stderr)
        for output in result.outputs:
            print(f"{result.model.name} -> {output}", flush=True)

    results = automation.slice_models(
        models,
        args.out,
        settings,
        overwrite=args.overwrite,
        orca=args.orca,
        on_result=report,
    )
    return not any(result.error for result in results)


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="fleetslice")
    commands = root.add_subparsers(dest="command", required=True)

    add_cmd = commands.add_parser(
        "add",
        help="save a printer",
        epilog="OctoPrint reads its API key from FLEETSLICE_API_KEY and PrusaLink its "
        "password from FLEETSLICE_PASSWORD, and Bambu Lab its LAN access code from "
        "FLEETSLICE_ACCESS_CODE; otherwise you are asked.",
    )
    add_cmd.add_argument("name")
    add_cmd.add_argument("address", help="IP or hostname, optionally with :port")
    add_cmd.add_argument("--kind", choices=CONNECTORS, default="moonraker")
    add_cmd.add_argument("--user", help="PrusaLink user name (default: maker)")
    add_cmd.add_argument("--serial", help="Bambu Lab serial number")
    add_cmd.add_argument("--model", help='e.g. "Bambu Lab A1 mini"; needed for Bambu Lab')

    commands.add_parser("list", help="show saved printers")
    commands.add_parser("discover", help="look for printers on this network")

    status_cmd = commands.add_parser("status", help="show what a printer is doing")
    status_cmd.add_argument("name")

    upload_cmd = commands.add_parser("upload", help="send a file without printing it")
    upload_cmd.add_argument("name")
    upload_cmd.add_argument("file", type=Path)
    upload_cmd.add_argument("--overwrite", action="store_true")

    watch_cmd = commands.add_parser("watch", help="upload new G-code from a folder")
    watch_cmd.add_argument("name")
    watch_cmd.add_argument("folder", type=Path)
    watch_cmd.add_argument("--interval", type=float, default=2.0, help="seconds between checks")
    watch_cmd.add_argument(
        "--settle", type=float, default=5.0, help="seconds a file must stay unchanged"
    )
    watch_cmd.add_argument("--existing", action="store_true", help="also send files already there")

    slice_cmd = commands.add_parser("slice", help="turn STL files into G-code")
    slice_cmd.add_argument("models", nargs="+", type=Path, help="STL files or folders")
    slice_cmd.add_argument("--out", type=Path, default=Path("."), help="output folder")
    slice_cmd.add_argument("--printer", default=automation.U1_MACHINE, help="machine profile")
    slice_cmd.add_argument("--process", default=automation.U1_PROCESS, help="process profile")
    slice_cmd.add_argument(
        "--filament", action="append", help="once for all toolheads, or once per toolhead"
    )
    slice_cmd.add_argument("--toolhead", type=int, default=1)
    slice_cmd.add_argument("--plate", help="bed plate type")
    slice_cmd.add_argument("--set", action="append", default=[], metavar="KEY=VALUE")
    slice_cmd.add_argument("--orca", help="path to the Orca program")
    slice_cmd.add_argument("--overwrite", action="store_true")

    add_fleet_commands(commands)
    return root


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        match args.command:
            case "add":
                add(args.name, args.address, args.kind, args.user, args.serial, args.model)
            case "list":
                for name, printer in config.load().items():
                    print(f"{name}\t{printer.kind}\t{printer.url}")
            case "discover":
                from fleetslice import discovery

                found = discovery.discover()
                for printer in found:
                    print(f"{printer.kind}\t{printer.host}\t{printer.label()}"
                          + (f"\tserial {printer.serial}" if printer.serial else ""))
                if not found:
                    print("No printer found on this network.")
            case "status":
                show_status(args.name)
            case "upload":
                remote = connect(args.name).upload(args.file, overwrite=args.overwrite)
                print(f"Uploaded {remote}. Start it from the printer when ready.")
            case "watch":
                watch(args)
            case "slice":
                return 0 if slice_files(args) else 1
            case "fleet":
                show_fleet()
            case "set":
                set_printer(args)
            case "bed-clear":
                print_queue.PrintQueue().mark_bed_clear(args.name)
                print(f"{args.name}: bed marked clear for one print.")
            case "pause" | "resume" | "cancel":
                getattr(connect(args.name), args.command)()
                print(f"{args.name}: {args.command} sent.")
            case "queue":
                queue_command(args)
            case "dispatch":
                dispatch(args)
    except (
        PrinterError,
        engine.EngineError,
        print_queue.QueueError,
        OSError,
        ValueError,
        TypeError,
    ) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0
