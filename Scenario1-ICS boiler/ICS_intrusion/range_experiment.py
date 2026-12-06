# Run repeatable cyber-range trials and export measured evidence.

# python range_experiment.py --runs 20 --output experiment_01
#Trials stop on the first failure. No manual-baseline speedup is inferred.

import argparse
import csv
import hashlib
import json
import math
import platform
import statistics
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import ics_intrusion as app

DEFAULT_RUNS = 20
TIMING_TREE = {
    "orchestration": {
        "orchestration_logic": {
            "authentication": {},
            "runtime_start_request": {},
            "runtime_status_request": {},
        },
        "runtime_stop_request": {},
        "runtime_stop_verification": {},
    },
    "scenario_execution": {
        "tool_initialization": {},
        "baseline_verification": {},
        "fault_injection": {},
        "fault_detection": {},
        "state_recovery": {},
        "recovery_verification": {},
    },
}


#Verify a usable starting state - we are not enforcing a specific physical state, just that the boiler is running and ready for testing.
# we are not looking to achieve an identical physical snapshot
def wait_for_running(client, timeout=10):
    return app.wait_for_boiler_running(client, timeout)


#Use the same injection and recovery implementation as the single-run script. 
def run_trial(logger, timings, evidence):
    evidence.update(started_test=None, status_test=None, finished_test=None, stopped_status=None)
    with timings.aggregate("orchestration", app.ORCHESTRATION_PHASES), timings.measure("total_run"):
        with timings.measure("orchestration_logic"):
            with timings.measure("authentication"):
                headers = app.getHeaders(logger)
            with timings.measure("runtime_start_request"):
                evidence["started_test"] = app.instrument_tool(headers, "start", logger)
            with timings.measure("runtime_status_request"):
                evidence["status_test"] = app.wait_for_runtime_running(headers, logger)

        with timings.measure("scenario_execution"):
            client = None
            try:
                with timings.measure("tool_initialization"):
                    client = app.ModbusTcpClient(app.RUNTIME_IP, port=502)
                    if not client.connect():
                        raise ConnectionError("Cannot connect to simulator")
                with timings.measure("baseline_verification"):
                    evidence["initial_state"] = app.prepare_boiler(client, logger, timings, evidence)
                app.run_boiler_test(client, logger, timings)
                with timings.measure("recovery_verification"):
                    evidence["recovered_state"] = wait_for_running(client)
            finally:
                if client is not None:
                    client.close()

        # Record the stop response only after successful recovery verification.
        with timings.measure("runtime_stop_request"):
            evidence["finished_test"] = app.instrument_tool(headers, "stop", logger)
        with timings.measure("runtime_stop_verification"):
            evidence["stopped_status"] = app.wait_for_runtime_stopped(headers, logger)

    return evidence


#Report successful span durations separately from failed/interrupted spans.
#For consistency 
#  1) we are reporting the number of attempted, successful, failed, and interrupted spans for each phase.
#  2) we are reporting the mean, median, and 95th percentile of successful span durations for each phase.
# these values can be used to compare the performance of different phases across multiple trials.
def grouped_timings(trials, timing_rows):
    """Use complete successful trials for an additive hierarchy of mean times."""
    successful_ids = {trial["run_id"] for trial in trials if trial["status"] == "success"}
    by_run = {}
    for row in timing_rows:
        name = row["phase"]
        if name == "injection_script_invocation":
            name = "scenario_execution"
        by_run.setdefault(row["run_id"], {}).setdefault(name, []).append(row)

    def phase_names(tree):
        names = set(tree)
        for children in tree.values():
            names.update(phase_names(children))
        return names

    required = (phase_names(TIMING_TREE) - {"orchestration"}) | {"total_run"}
    samples = []
    for run_id in successful_ids:
        rows = by_run.get(run_id, {})
        if not all(len(rows.get(name, [])) == 1 and rows[name][0]["status"] == "success"
                   for name in required):
            continue
        values = {name: float(rows[name][0]["elapsed_ms"]) for name in required}
        # Older CSVs have the components but no explicit orchestration total.
        values["orchestration"] = sum(values[name] for name in app.ORCHESTRATION_PHASES)
        samples.append(values)

    def mean(values):
        return statistics.mean(values) if values else None

    def build(tree, prefix=""):
        result = {}
        for index, (phase, children) in enumerate(tree.items(), 1):
            number = f"{prefix}.{index}" if prefix else str(index)
            node = {
                "number": number,
                "mean_ms": mean([sample[phase] for sample in samples]),
            }
            if children:
                node["components"] = build(children, number)
                node["other_time_ms"] = mean([
                    sample[phase] - sum(sample[child] for child in children)
                    for sample in samples
                ])
            result[phase] = node
        return result

    return {
        "complete_successful_trials": len(samples),
        "excluded_trials": len(trials) - len(samples),
        "steps": build(TIMING_TREE),
        "total_mean_ms": mean([sample["total_run"] for sample in samples]),
        "other_time_ms": mean([
            sample["total_run"] - sample["orchestration"] - sample["scenario_execution"]
            for sample in samples
        ]),
    }


def format_timing_report(hierarchy):
    count = hierarchy["complete_successful_trials"]
    lines = [f"Mean times in milliseconds across {count} complete successful trials."]
    if hierarchy["excluded_trials"]:
        lines.append(f"Failed or incomplete trials excluded: {hierarchy['excluded_trials']}")
    if not count:
        lines.append("No complete successful trial is available for this hierarchy.")
        return "\n".join(lines)

    def append_nodes(nodes, indent=""):
        for name, node in nodes.items():
            lines.append(f"{indent}{node['number']} {name}: {node['mean_ms']:.3f} ms")
            if "components" in node:
                append_nodes(node["components"], indent + "  ")
                lines.append(f"{indent}  Other time within {name}: {node['other_time_ms']:.3f} ms")

    append_nodes(hierarchy["steps"])
    lines.append(f"Other time outside the two groups: {hierarchy['other_time_ms']:.3f} ms")
    lines.append(f"Overall mean: {hierarchy['total_mean_ms']:.3f} ms")
    lines.append("Orchestration is setup plus shutdown time; it excludes scenario execution.")
    lines.append("Parent totals include their components. Add only the two top-level totals and outside time.")
    return "\n".join(lines)


def summarize(trials, timing_rows, requested_runs):
    phases = {}
    for phase in sorted({row["phase"] for row in timing_rows}):
        rows = [row for row in timing_rows if row["phase"] == phase]
        durations = sorted(row["elapsed_ms"] for row in rows if row["status"] == "success")
        phases[phase] = {
            "attempted": len(rows),
            "successful": len(durations),
            "failed": sum(row["status"] == "failed" for row in rows),
            "interrupted": sum(row["status"] == "interrupted" for row in rows),
            "incomplete": sum(row["status"] == "incomplete" for row in rows),
            "mean_ms": statistics.mean(durations) if durations else None,
            "median_ms": statistics.median(durations) if durations else None,
            "p95_ms": durations[math.ceil(0.95 * len(durations)) - 1] if durations else None,
        }
    succeeded = sum(trial["status"] == "success" for trial in trials)
    return {
        "requested_trials": requested_runs,
        "attempted_trials": len(trials),
        "successful_trials": succeeded,
        "failed_trials": sum(trial["status"] == "failed" for trial in trials),
        "interrupted_trials": sum(trial["status"] == "interrupted" for trial in trials),
        "not_attempted_trials": requested_runs - len(trials),
        "success_rate_of_attempted": succeeded / len(trials) if trials else None,
        "phases": phases,
        "timing_hierarchy": grouped_timings(trials, timing_rows),
        "notes": [
            "Durations are end-to-end times including network, polling and logging.",
            "Parent phases include child phases; do not sum overlapping durations.",
            "Orchestration sums orchestration_logic, runtime_stop_request, and runtime_stop_verification.",
            "The numbered timing hierarchy uses the same complete successful trials for every mean.",
            "Baseline verification includes baseline recovery when preparation is needed.",
            "Phase statistics include successful spans even if a later phase fails.",
            "Starting states are recorded and checked for readiness, not reset identically.",
            "Invocation is an in-process function call, not a subprocess launch.",
            "Runtime start timing ends at the API response; baseline verification checks readiness.",
        ],
    }


def run_experiment(runs, output, logger=None):
    if runs < 1:
        raise ValueError("runs must be at least 1")
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    logger = app.getloggger() if logger is None else logger
    manifest = {
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "requested_trials": runs,
        "python": platform.python_version(),
        "runtime_ip": app.RUNTIME_IP,
        "fault_temperature": app.FAULTY_TEMP,
        "poll_interval_seconds": app.POLL_INTERVAL_MILISECONDS,
        "test_timeout_seconds": app.TEST_TIMEOUT_SECONDS,
        "recovery_timeout_seconds": app.RECOVERY_TIMEOUT_SECONDS,
        "source_sha256": {
            path.name: hashlib.sha256(path.read_bytes()).hexdigest()
            for path in (Path(__file__), Path(app.__file__))
        },
        "stop_policy": "Stop after the first failed or interrupted trial",
    }
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    trials, timing_rows = [], []
    for number in range(1, runs + 1):
        timings = app.RunTimings()
        trial = {"trial": number, "run_id": timings.run_id, "status": "success"}
        logger.info("EXPERIMENT trial=%s/%s run=%s", number, runs, timings.run_id)
        try:
            run_trial(logger, timings, trial)
        except KeyboardInterrupt:
            trial.update(status="interrupted", error_type="KeyboardInterrupt")
        except Exception as exc:
            trial.update(status="failed", error_type=type(exc).__name__)
            logger.exception("Experiment trial %s failed", number)
        trials.append(trial)
        timing_rows.extend(timings.rows)
        # Write every trial before considering another run; export errors stop execution.
        if timings.rows:
            with (output / "timings.csv").open("a", newline="", encoding="utf-8") as file:
                writer = csv.DictWriter(file, fieldnames=list(timings.rows[0]))
                if file.tell() == 0:
                    writer.writeheader()
                writer.writerows(timings.rows)
        with (output / "trials.jsonl").open("a", encoding="utf-8") as file:
            file.write(json.dumps(trial) + "\n")
        summary = summarize(trials, timing_rows, runs)
        (output / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
        (output / "timing_report.txt").write_text(
            format_timing_report(summary["timing_hierarchy"]) + "\n", encoding="utf-8"
        )
        if trial["status"] != "success":
            break
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=20, help="Number of sequential trials (default: 1)")
    parser.add_argument("--output", type=Path, help="New directory for experiment results")
    args = parser.parse_args(argv)
    if args.runs < 1:
        parser.error("--runs must be at least 1")
    output = args.output or Path(__file__).with_name("experiment_" + uuid4().hex[:12])
    if output.exists():
        parser.error("--output must be a new directory to preserve previous results")
    summary = run_experiment(args.runs, output)
    print(f"Successful trials: {summary['successful_trials']}/{summary['attempted_trials']} attempted "
          f"({summary['requested_trials']} requested)")
    print(format_timing_report(summary["timing_hierarchy"]))
    print(f"Evidence saved to {output.resolve()}")
    return 0 if summary["successful_trials"] == args.runs else 1

if __name__ == "__main__":
    raise SystemExit(main())
