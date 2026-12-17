"""Why a queued job is not printing yet, in words. Display only; print_queue decides."""

from collections.abc import Mapping

from printbridge import fleet, print_queue
from printbridge.connectors import IDLE_STATES


def reason(
    job: print_queue.Job,
    state: print_queue.State,
    snapshots: Mapping[str, fleet.Snapshot],
    dispatching: bool,
) -> str:
    """One line per thing that stands in the way, or what is happening."""
    lines = []
    for run in state.runs:
        if run.job_id == job.id:
            lines.append(_run_line(run, state, snapshots, dispatching))
    if job.held:
        lines.append(f"Held: {job.held}")
    elif state.waiting(job) > 0:
        lines.append(_waiting_line(job, state, snapshots, dispatching))
    return "\n".join(lines)


def _run_line(
    run: print_queue.Run,
    state: print_queue.State,
    snapshots: Mapping[str, fleet.Snapshot],
    dispatching: bool,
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
    free = [
        name for name, found in suitable
        if found in IDLE_STATES and not any(run.printer == name for run in state.runs)
    ]
    if not free:
        busy = ", ".join(name for name, _ in suitable)
        return f"{prefix} for a free printer ({busy} is taken)."
    if not dispatching:
        return f"{prefix}: {free[0]} can take it once the dispatcher is started."
    return f"{prefix}: about to be sent to {free[0]}."
