"""Command-line interface."""

import argparse
import getpass
import os
import sys
from pathlib import Path

from printbridge import automation, config, engine
from printbridge.automation import candidate_urls, connect
from printbridge.connectors import CONNECTORS, PrinterError

# Kind -> (environment variable, prompt). Secrets are never taken from the command line.
SECRETS = {
    "octoprint": ("PRINTBRIDGE_API_KEY", "OctoPrint API key: "),
    "prusalink": ("PRINTBRIDGE_PASSWORD", "PrusaLink password: "),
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


def add(name: str, address: str, kind: str, username: str | None) -> None:
    candidate_urls(address, kind)  # reject a bad address before asking for the secret
    printer = automation.add_printer(
        name, address, kind, username=username, secret=read_secret(kind)
    )
    print(f"Saved {name} ({printer.url})")


def show_status(name: str) -> None:
    status = connect(name).status()
    print(f"State: {status.state}")
    if status.filename:
        print(f"File:  {status.filename} ({status.progress:.0%})")
    for heater in status.temperatures:
        print(f"{heater.name:<4} {heater.actual:6.1f} / {heater.target:.0f} °C")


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
    root = argparse.ArgumentParser(prog="printbridge")
    commands = root.add_subparsers(dest="command", required=True)

    add_cmd = commands.add_parser(
        "add",
        help="save a printer",
        epilog="OctoPrint reads its API key from PRINTBRIDGE_API_KEY and PrusaLink its "
        "password from PRINTBRIDGE_PASSWORD; otherwise you are asked.",
    )
    add_cmd.add_argument("name")
    add_cmd.add_argument("address", help="IP or hostname, optionally with :port")
    add_cmd.add_argument("--kind", choices=CONNECTORS, default="moonraker")
    add_cmd.add_argument("--user", help="PrusaLink user name (default: maker)")

    commands.add_parser("list", help="show saved printers")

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

    return root


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        match args.command:
            case "add":
                add(args.name, args.address, args.kind, args.user)
            case "list":
                for name, printer in config.load().items():
                    print(f"{name}\t{printer.kind}\t{printer.url}")
            case "status":
                show_status(args.name)
            case "upload":
                remote = connect(args.name).upload(args.file, overwrite=args.overwrite)
                print(f"Uploaded {remote}. Start it from the printer when ready.")
            case "watch":
                watch(args)
            case "slice":
                return 0 if slice_files(args) else 1
    except (PrinterError, engine.EngineError, OSError, ValueError, TypeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0
