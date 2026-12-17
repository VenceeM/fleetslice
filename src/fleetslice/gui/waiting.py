"""Why a queued job is not printing yet, in words. Display only; print_queue decides."""

from collections.abc import Mapping

from fleetslice import fleet, inventory, print_queue
from fleetslice.connectors import IDLE_STATES


def reason(
    job: print_queue.Job,
    state: print_queue.State,
    snapshots: Mapping[str, fleet.Snapshot],
    dispatching: bool,
    usage: inventory.Usage | None = None,
) -> str:
    """One line per thing that stands in the way, or what is happening."""
    usage = usage or inventory.Usage()
    lines = []
    for run in state.runs:
        if run.job_id == job.id:
            lines.append(_run_line(run, state, snapshots, dispatching, usage))
    if job.held:
        lines.append(f"Held: {job.held}")
    elif state.waiting(job) > 0:
        lines.append(_waiting_line(job, state, snapshots, dispatching, usage))
    return "\n".join(lines)


def _run_line(
    run: print_queue.Run,
    state: print_queue.State,
    snapshots: Mapping[str, fleet.Snapshot],
    dispatching: bool,
    usage: inventory.Usage,
) -> str:
    match run.state:
        case "staged":
            snapshot = snapshots.get(run.printer)
            needs = []
            if snapshot:
                mark = state.beds.get(run.printer)
                if not snapshot.printer.auto_start:
                    needs.append("auto-start is off")
                if not mark or mark.url != snapshot.printer.url or not mark.fresh():
                    needs.append("the bed is not marked clear")
                if snapshot.state not in IDLE_STATES:
                    needs.append(f"the printer is {snapshot.state}")
            if not dispatching:
                needs.append("the dispatcher is stopped")
            short = usage.shortages(run.printer, run.tools)
            if short and usage.hold_when_low:
                needs.append("not enough filament (" + "; ".join(short) + ")")
            why = f" Not started: {', '.join(needs)}." if needs else ""
            return f"On {run.printer}, ready.{why}"
        case "attention":
            return f"{run.printer} needs you: {run.message}"
        case _:
            return f"{run.state.capitalize()} on {run.printer}."


def _waiting_line(
    job: print_queue.Job,
    state: print_queue.State,
    snapshots: Mapping[str, fleet.Snapshot],
    dispatching: bool,
    usage: inventory.Usage,
) -> str:
    count = state.waiting(job)
    prefix = f"{count} waiting"
    if not snapshots:
        return f"{prefix}: the printers have not been checked yet."
    unsuitable, suitable = [], []
    for name, snapshot in sorted(snapshots.items()):
        why = print_queue.incompatibility(job, snapshot)
        if not snapshot.status:
            unsuitable.append(f"{name}: unreachable")
        elif why:
            unsuitable.append(f"{name}: {why}")
        else:
            suitable.append((name, snapshot.state))
    if not suitable:
        return f"{prefix}: no printer can take it. " + "; ".join(unsuitable)
    short = {name: usage.shortages(name, job.tools) for name, _ in suitable}
    low = [f"{name}: {'; '.join(short[name])}" for name, _ in suitable if short[name]]
    if usage.hold_when_low:
        suitable = [(name, found) for name, found in suitable if not short[name]]
        if not suitable:
            return (f"{prefix}: not enough filament. {'. '.join(low)}. Load another spool or "
                    "correct its weight under Spools.")
    note = f" Low filament, {'. '.join(low)}." if low else ""
    free = [
        name for name, found in suitable
        if found in IDLE_STATES and not any(run.printer == name for run in state.runs)
    ]
    if not free:
        busy = ", ".join(name for name, _ in suitable)
        return f"{prefix} for a free printer ({busy} is taken).{note}"
    if not dispatching:
        return f"{prefix}: {free[0]} can take it once the dispatcher is started.{note}"
    return f"{prefix}: about to be sent to {free[0]}.{note}"
