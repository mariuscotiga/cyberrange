import unittest
import csv
import tempfile
from pathlib import Path
from unittest.mock import Mock, call, patch

import ics_intrusion as app


def response(registers=(), error=False):
    result = Mock()
    result.isError.return_value = error
    result.registers = list(registers)
    return result


class BoilerTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.client.connect.return_value = True
        self.client.write_register.return_value = response()
        self.logger = Mock()
        for target in ('logTimestamp', 'time.sleep'):
            patcher = patch.object(app, target) if '.' not in target else patch('ics_intrusion.' + target)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_successful_test_recovers_and_closes(self):
        self.client.read_holding_registers.side_effect = [
            response([2, 0, 0, 180]), response([0]),
        ]
        with patch.object(app, 'ModbusTcpClient', return_value=self.client):
            app.boilerTest(self.logger)
        self.client.close.assert_called_once_with()
        self.assertEqual(self.client.write_register.call_args_list[-2:], [
            call(app.HEAT_ADDR, 1, device_id=app.DEVICE_ID),
            call(app.START_ADDR, 1, device_id=app.DEVICE_ID),
        ])

    def test_failed_connection_closes_without_writes(self):
        self.client.connect.return_value = False
        with patch.object(app, 'ModbusTcpClient', return_value=self.client):
            with self.assertRaises(ConnectionError):
                app.boilerTest(self.logger)
        self.client.write_register.assert_not_called()
        self.client.close.assert_called_once_with()

    def test_recovery_deadline_is_relative_to_current_clock(self):
        self.client.read_holding_registers.side_effect = [response([2]), response([0])]
        with patch.object(app.time, 'monotonic', side_effect=[1000, 1000, 1001]):
            app.restore_boiler_state(self.client, self.logger)
        self.assertEqual(self.client.read_holding_registers.call_count, 2)

    def test_recovery_stops_actual_plc_start_register_before_waiting(self):
        # Literal addresses from Prototype_Plc/pous/programs/main.st:
        # Start=%MW0, Heat=%MW1. Turning off Heat alone leaves status=1.
        registers = {0: 1, 1: 1, 10: 50, 17: 180, 18: 1}
        observed_statuses = []

        def write(address, value, **kwargs):
            registers[address] = value
            return response()

        def read(address, **kwargs):
            self.assertEqual(address, 12)
            temperature = registers[17] if registers[18] == 1 else 25
            trip = temperature > 100 or registers[10] < 80
            status = 2 if trip else (1 if registers[0] == 1 else 0)
            observed_statuses.append(status)
            return response([status])

        self.client.write_register.side_effect = write
        self.client.read_holding_registers.side_effect = read
        with patch.object(app.time, 'monotonic', side_effect=[1000, 1000, 1010]):
            app.restore_boiler_state(self.client, self.logger)

        self.assertEqual(observed_statuses, [0])
        self.assertEqual(self.client.write_register.call_args_list[0],
                         call(0, 0, device_id=app.DEVICE_ID))
        self.assertEqual((registers[0], registers[1], registers[18]), (1, 1, 0))

    def test_recovery_timeout_does_not_restart(self):
        self.client.read_holding_registers.return_value = response([2])
        with patch.object(app.time, 'monotonic', side_effect=[1000, 1000, 1010]):
            with self.assertRaisesRegex(TimeoutError, 'last value was 2, expected 0'):
                app.restore_boiler_state(self.client, self.logger)
        self.assertEqual(self.client.write_register.call_count, 4)

    def test_failed_recovery_write_still_attempts_remaining_resets(self):
        self.client.write_register.side_effect = [response(error=True)] + [response()] * 3
        with self.assertRaisesRegex(RuntimeError, 'Failed to restore'):
            app.restore_boiler_state(self.client, self.logger)
        self.assertEqual(self.client.write_register.call_count, 4)
        self.client.read_holding_registers.assert_not_called()

    def test_recovery_read_error_does_not_restart(self):
        self.client.read_holding_registers.return_value = response(error=True)
        with self.assertRaisesRegex(RuntimeError, 'Failed to read operational status'):
            app.restore_boiler_state(self.client, self.logger)
        self.assertEqual(self.client.write_register.call_count, 4)

    def test_detection_timeout_attempts_recovery(self):
        with patch.object(app.time, 'monotonic', side_effect=[1000, 1050]), \
                patch.object(app, 'restore_boiler_state') as restore:
            with self.assertRaisesRegex(TimeoutError, 'Safety fault'):
                app.run_boiler_test(self.client, self.logger)
        restore.assert_called_once_with(self.client, self.logger)

    def test_original_failure_survives_recovery_failure_and_connection_closes(self):
        self.client.write_register.return_value = response(error=True)
        with patch.object(app, 'ModbusTcpClient', return_value=self.client), \
                patch.object(app, 'restore_boiler_state', side_effect=RuntimeError('Recovery failed')):
            with self.assertRaisesRegex(RuntimeError, 'Temperature write failed'):
                app.boilerTest(self.logger)
        self.client.close.assert_called_once_with()
        self.logger.exception.assert_called_once()

    def test_main_logs_runtime_traceback_and_preserves_failure(self):
        failure = TimeoutError('Recovery failed')
        with patch.object(app, 'getloggger', return_value=self.logger), \
                patch.object(app, 'getHeaders', return_value={}), \
                patch.object(app, 'instrument_tool', return_value={'status': 'running'}), \
                patch.object(app.RunTimings, 'report'), \
                patch.object(app, 'boilerTest', side_effect=failure):
            with self.assertRaises(TimeoutError) as caught:
                app.main()
        self.assertIs(caught.exception, failure)
        self.logger.exception.assert_called_once_with('Intrusion simulation failed')


class TimingTests(unittest.TestCase):
    def test_nested_spans_use_elapsed_time_and_preserve_failure(self):
        timings = app.RunTimings()
        failure = RuntimeError('test failure')
        with patch.object(app.time, 'perf_counter_ns',
                          side_effect=[0, 1_000_000, 4_000_000, 6_000_000]):
            with self.assertRaises(RuntimeError) as caught:
                with timings.measure('parent'):
                    with timings.measure('child'):
                        raise failure
        self.assertIs(caught.exception, failure)
        child, parent = timings.rows
        self.assertEqual((child['elapsed_ms'], parent['elapsed_ms']), (3, 6))
        self.assertEqual(child['parent_phase'], 'parent')
        self.assertEqual(parent['parent_phase'], '')
        self.assertTrue(all(row['status'] == 'failed' for row in timings.rows))
        self.assertTrue(all(row['error_type'] == 'RuntimeError' for row in timings.rows))

    def test_interruption_is_recorded(self):
        timings = app.RunTimings()
        with self.assertRaises(KeyboardInterrupt):
            with timings.measure('test'):
                raise KeyboardInterrupt
        self.assertEqual(timings.rows[0]['status'], 'interrupted')

    def test_csv_appends_runs_with_one_header(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'timings.csv'
            run_ids = []
            for _ in range(2):
                timings = app.RunTimings()
                run_ids.append(timings.run_id)
                with timings.measure('total_run'):
                    pass
                timings.report(Mock(), path)
            with path.open(newline='', encoding='utf-8') as source:
                rows = list(csv.DictReader(source))
        self.assertEqual([row['run_id'] for row in rows], run_ids)
        self.assertNotEqual(run_ids[0], run_ids[1])
        self.assertTrue(all(float(row['elapsed_ms']) >= 0 for row in rows))

    def run_mocked_main(self, connected):
        client = Mock()
        client.connect.return_value = connected
        client.write_register.return_value = response()
        client.read_holding_registers.side_effect = [response([2, 0, 0, 180]), response([0])]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'timings.csv'
            with patch.object(app, 'TIMING_FILE', path), \
                    patch.object(app, 'getloggger', return_value=Mock()), \
                    patch.object(app, 'getHeaders', return_value={}), \
                    patch.object(app, 'instrument_tool', return_value={'status': 'running'}), \
                    patch.object(app, 'logTimestamp'), \
                    patch.object(app, 'ModbusTcpClient', return_value=client):
                if connected:
                    app.main()
                else:
                    with self.assertRaises(ConnectionError):
                        app.main()
            with path.open(newline='', encoding='utf-8') as source:
                rows = {row['phase']: row for row in csv.DictReader(source)}
        client.close.assert_called_once()
        return rows

    def test_main_exports_all_phases(self):
        rows = self.run_mocked_main(connected=True)
        self.assertEqual(set(rows), {
            'total_run', 'orchestration_logic', 'injection_script_invocation',
            'tool_initialization', 'fault_injection', 'fault_detection', 'state_recovery',
            'runtime_stop_request',
        })
        self.assertTrue(all(row['status'] == 'success' for row in rows.values()))
        invocation_ms = float(rows['injection_script_invocation']['elapsed_ms'])
        children_ms = sum(float(row['elapsed_ms']) for row in rows.values()
                          if row['parent_phase'] == 'injection_script_invocation')
        self.assertGreaterEqual(invocation_ms, children_ms)

    def test_connection_failure_exports_partial_run(self):
        rows = self.run_mocked_main(connected=False)
        self.assertEqual(rows['orchestration_logic']['status'], 'success')
        for phase in ('tool_initialization', 'injection_script_invocation', 'total_run'):
            self.assertEqual(rows[phase]['status'], 'failed')
            self.assertEqual(rows[phase]['error_type'], 'ConnectionError')
        self.assertNotIn('state_recovery', rows)

    def test_main_returns_start_status_and_stop_responses(self):
        payloads = [{'message': 'started'}, {'status': 'running'}, {'message': 'stopped'}]
        with patch.object(app, 'getloggger', return_value=Mock()), \
                patch.object(app, 'getHeaders', return_value={}), \
                patch.object(app, 'instrument_tool', side_effect=payloads) as instrument, \
                patch.object(app, 'boilerTest'), patch.object(app.RunTimings, 'report'):
            results = app.main()
        self.assertEqual(results, dict(zip(('started_test', 'status_test', 'finished_test'), payloads)))
        self.assertEqual([item.args[1] for item in instrument.call_args_list], ['start', 'status', 'stop'])

    def test_main_keeps_status_check_before_injection(self):
        with patch.object(app, 'getloggger', return_value=Mock()), \
                patch.object(app, 'getHeaders', return_value={}), \
                patch.object(app, 'instrument_tool', return_value={'status': 'stopped'}), \
                patch.object(app, 'boilerTest') as boiler, patch.object(app.RunTimings, 'report'):
            with self.assertRaisesRegex(RuntimeError, 'PLC is not running'):
                app.main()
        boiler.assert_not_called()


if __name__ == '__main__':
    unittest.main()
