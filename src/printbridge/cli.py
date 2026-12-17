"""Command-line interface."""

import argparse
import sys
from pathlib import Path

from printbridge import config
from printbridge.connectors import CONNECTORS, Connector, PrinterError


def candidate_urls(address: str) -> list[str]:
    """Expand a bare host into the places Moonraker usually listens."""
    url = address if "://" in address else f"http://{address}"
    url = url.rstrip("/")
    host = url.split("://", 1)[1]
    has_port = ":" in host.rsplit("]", 1)[-1]
    return [url] if has_port else [f"{url}:7125", url]


def add(name: str, address: str, kind: str) -> None:
    failures = []
    for url in candidate_urls(address):
        try:
            CONNECTORS[kind](url).status()
        except PrinterError as error:
            failures.append(str(error))
            continue
        config.save(config.load() | {name: config.Printer(kind, url)})
        print(f"Saved {name} ({url})")
        return
    raise PrinterError("\n".join(failures))


def connect(name: str) -> Connector:
    printer = config.load().get(name)
    if printer is None:
        raise PrinterError(f"no printer called {name}; see 'printbridge list'")
    return CONNECTORS[printer.kind](printer.url)


def show_status(name: str) -> None:
    status = connect(name).status()
    print(f"State: {status.state}")
    if status.filename:
        print(f"File:  {status.filename} ({status.progress:.0%})")
    for heater in status.temperatures:
        print(f"{heater.name:<4} {heater.actual:6.1f} / {heater.target:.0f} °C")


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="printbridge")
    commands = root.add_subparsers(dest="command", required=True)

    add_cmd = commands.add_parser("add", help="save a printer")
    add_cmd.add_argument("name")
    add_cmd.add_argument("address", help="IP or hostname, optionally with :port")
    add_cmd.add_argument("--kind", choices=CONNECTORS, default="moonraker")

    commands.add_parser("list", help="show saved printers")

    status_cmd = commands.add_parser("status", help="show what a printer is doing")
    status_cmd.add_argument("name")

    upload_cmd = commands.add_parser("upload", help="send a file without printing it")
    upload_cmd.add_argument("name")
    upload_cmd.add_argument("file", type=Path)
    upload_cmd.add_argument("--overwrite", action="store_true")

    return root


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        match args.command:
            case "add":
                add(args.name, args.address, args.kind)
            case "list":
                for name, printer in config.load().items():
                    print(f"{name}\t{printer.kind}\t{printer.url}")
            case "status":
                show_status(args.name)
            case "upload":
                remote = connect(args.name).upload(args.file, overwrite=args.overwrite)
                print(f"Uploaded {remote}. Start it from the printer when ready.")
    except (PrinterError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0
