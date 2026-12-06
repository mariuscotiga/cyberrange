"""Compile controlled Given/When/Then SDL into a platform-independent plan.

Compilation uses only the Python standard library and never connects to a target.
Only --execute loads the OpenPLC adapter and performs the scenario.
"""

import argparse
from contextlib import nullcontext
import json
import math
from pathlib import Path


def require_fields(value, fields, label):
    if not isinstance(value, dict) or set(value) != set(fields):
        raise ValueError(f"{label} must contain exactly: {', '.join(fields)}")


def positive_number(value, label):
    if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
        raise ValueError(f"{label} must be a finite positive number")


def compile_scenario(scenario):
    """Version 1 supports one sensor override, an expected trip, and recovery."""
    require_fields(scenario, ('sdl_version', 'id', 'description', 'target',
                              'given', 'when', 'then', 'finally'), 'scenario')
    if scenario['sdl_version'] != '1.0':
        raise ValueError('Unsupported SDL version')
    for field in ('id', 'description', 'target'):
        if not isinstance(scenario[field], str) or not scenario[field].strip():
            raise ValueError(f'{field} must be a nonempty string')
    given, when, then, recovery = (scenario[key] for key in ('given', 'when', 'then', 'finally'))
    require_fields(given, ('state', 'faults', 'within_s'), 'given')
    require_fields(when, ('action', 'sensor', 'value', 'unit'), 'when')
    require_fields(then, ('state', 'within_s', 'poll_interval_ms'), 'then')
    require_fields(recovery, ('action', 'profile', 'within_s', 'verify_state', 'verify_within_s'), 'finally')
    if given['state'] != 'running' or given['faults'] != 'disabled':
        raise ValueError('given requires running state with injected faults disabled')
    if when['action'] != 'override_sensor':
        raise ValueError('Unsupported when action')
    for field in ('sensor', 'unit'):
        if not isinstance(when[field], str) or not when[field].strip():
            raise ValueError(f'when.{field} must be a nonempty string')
    if type(when['value']) not in (int, float) or not math.isfinite(when['value']):
        raise ValueError('when.value must be a finite number')
    if then['state'] != 'safety_trip':
        raise ValueError('Version 1 supports the safety_trip postcondition')
    if (recovery['action'], recovery['profile'], recovery['verify_state']) != ('restore', 'operational', 'running'):
        raise ValueError('finally must restore the operational profile and verify running state')
    for label, value in (
        ('given.within_s', given['within_s']), ('then.within_s', then['within_s']),
        ('then.poll_interval_ms', then['poll_interval_ms']),
        ('finally.within_s', recovery['within_s']),
        ('finally.verify_within_s', recovery['verify_within_s']),
    ):
        positive_number(value, label)
    if then['poll_interval_ms'] / 1000 > then['within_s']:
        raise ValueError('Polling interval must not exceed the observation timeout')

    def step(identifier, operation, phase, **parameters):
        return {'id': identifier, 'operation': operation, 'target': scenario['target'],
                'phase': phase, 'parameters': parameters}

    return {
        'plan_version': '1.0', 'scenario_id': scenario['id'], 'target': scenario['target'],
        'orchestration': [step('prepare', 'runtime.prepare', 'orchestration_logic')],
        'execution': [
            step('connect', 'tool.initialize', 'tool_initialization'),
            step('given', 'state.await', 'baseline_verification', state='running',
                 faults='disabled', timeout_s=given['within_s']),
            step('when', 'sensor.override', 'fault_injection', sensor=when['sensor'],
                 value=when['value'], unit=when['unit']),
            step('then', 'state.await', 'fault_detection', state=then['state'],
                 timeout_s=then['within_s'], poll_interval_s=then['poll_interval_ms'] / 1000),
        ],
        'cleanup': [
            step('restore', 'state.restore', 'state_recovery', profile=recovery['profile'],
                 timeout_s=recovery['within_s']),
            step('verify', 'state.await', 'recovery_verification', state=recovery['verify_state'],
                 faults='disabled', timeout_s=recovery['verify_within_s']),
            step('disconnect', 'tool.close', 'tool_close'),
        ],
        'cleanup_policy': {
            'restore': 'after any attempted sensor override, including a partial failure',
            'verify': 'after successful restoration',
            'disconnect': 'always after entering the execution stage',
        },
    }


def execute_plan(plan, adapter, timings=None):
    """Adapter contract: validate(plan) and perform(operation, parameters).

    No platform imports or register addresses belong in this executor.
    Every attempted step is recorded, including cleanup failures.
    """
    adapter.validate(plan)  # Reject unsupported capabilities before any side effect.
    report = {'scenario_id': plan['scenario_id'], 'status': 'success', 'steps': []}
    injection_attempted = False

    def measure(phase):
        return timings.measure(phase) if timings is not None else nullcontext()

    def perform(step):
        record = {'id': step['id'], 'operation': step['operation'], 'status': 'success'}
        try:
            with measure(step['phase']):
                record['result'] = adapter.perform(step['operation'], step['parameters'])
        except (Exception, KeyboardInterrupt) as exc:
            record.update(status='interrupted' if isinstance(exc, KeyboardInterrupt) else 'failed',
                          error_type=type(exc).__name__, error=str(exc))
            raise
        finally:
            report['steps'].append(record)

    def cleanup():
        restored, first_error = False, None
        for step in plan['cleanup']:
            if ((step['operation'] == 'state.restore' and not injection_attempted)
                    or (step['operation'] == 'state.await' and not restored)):
                report['steps'].append({'id': step['id'], 'operation': step['operation'], 'status': 'skipped'})
                continue
            try:
                perform(step)
                if step['operation'] == 'state.restore':
                    restored = True
            except (Exception, KeyboardInterrupt) as exc:
                if first_error is None:
                    first_error = exc
        if first_error is not None:
            raise first_error

    try:
        with measure('total_run'):
            for step in plan['orchestration']:
                perform(step)
            with measure('scenario_execution'):
                try:
                    for step in plan['execution']:
                        if step['operation'] == 'sensor.override':
                            injection_attempted = True
                        perform(step)
                except (Exception, KeyboardInterrupt):
                    try:
                        cleanup()
                    except (Exception, KeyboardInterrupt):
                        pass  # Both failures remain in steps; retain the primary failure.
                    raise
                else:
                    cleanup()
    except (Exception, KeyboardInterrupt) as exc:
        report.update(status='interrupted' if isinstance(exc, KeyboardInterrupt) else 'failed',
                      error_type=type(exc).__name__, error=str(exc))
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('scenario', type=Path)
    parser.add_argument('--output', type=Path, help='New JSON file for the compiled plan')
    parser.add_argument('--execute', action='store_true', help='Execute on the platform specified by bindings')
    parser.add_argument('--bindings', type=Path, help='Platform bindings JSON (required for execution)')
    parser.add_argument('--results', type=Path, help='New results directory (required for execution)')
    args = parser.parse_args(argv)
    try:
        scenario = json.loads(args.scenario.read_text(encoding='utf-8-sig'))
        plan = compile_scenario(scenario)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    if args.execute and (args.bindings is None or args.results is None):
        parser.error('--execute requires --bindings and --results')
    if args.output:
        with args.output.open('x', encoding='utf-8') as file:
            json.dump(plan, file, indent=2)
    if not args.execute:
        print(json.dumps(plan, indent=2))
        return 0

    # Platform dependencies are loaded only for explicitly requested execution.
    from sdl_openplc import OpenPLCAdapter
    import ics_intrusion as app
    bindings = json.loads(args.bindings.read_text(encoding='utf-8-sig'))
    logger = app.getloggger()
    adapter = OpenPLCAdapter(bindings, logger)
    adapter.validate(plan)
    args.results.mkdir(parents=True, exist_ok=False)
    for name, value in (('scenario.json', scenario), ('plan.json', plan), ('bindings.json', bindings)):
        (args.results / name).write_text(json.dumps(value, indent=2), encoding='utf-8')
    timings = app.RunTimings()
    report = execute_plan(plan, adapter, timings)
    report['run_id'] = timings.run_id
    (args.results / 'result.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    timings.report(logger, args.results / 'timings.csv')
    print(f"Scenario {plan['scenario_id']}: {report['status']}; results: {args.results.resolve()}")
    return 0 if report['status'] == 'success' else 1


if __name__ == '__main__':
    raise SystemExit(main())
