"""OpenPLC binding of logical SDL capabilities to the existing Python script."""

import ics_intrusion as app
from range_experiment import wait_for_running


class OpenPLCAdapter:
    def __init__(self, bindings, logger):
        self.bindings = bindings
        self.logger = logger
        self.client = None

    def validate(self, plan):
        if self.bindings.get('binding_version') != '1.0':
            raise ValueError('Unsupported binding version')
        binding = self.bindings.get('targets', {}).get(plan['target'])
        if binding != {'adapter': 'openplc_modbus', 'configuration': 'ics_intrusion'}:
            raise ValueError(f"No supported OpenPLC binding for target {plan['target']}")
        for step in plan['execution']:
            if step['operation'] == 'sensor.override':
                parameters = step['parameters']
                if (parameters['sensor'], parameters['unit']) != ('temperature', 'degC'):
                    raise ValueError('This adapter supports only temperature overrides in degC')
                if type(parameters['value']) is not int or not 0 <= parameters['value'] <= 32767:
                    raise ValueError('OpenPLC temperature must be an integer from 0 to 32767')

    def perform(self, operation, parameters):
        if operation == 'runtime.prepare':
            headers = app.getHeaders(self.logger)
            app.instrument_tool(headers, 'start', self.logger)
            app.wait_for_runtime_running(headers, self.logger)
            return {'start_request_completed': True}
        if operation == 'tool.initialize':
            self.client = app.ModbusTcpClient(app.RUNTIME_IP, port=502)
            if not self.client.connect():
                raise ConnectionError('Cannot connect to simulator')
            return {'connected': True}
        if operation == 'tool.close':
            if self.client is not None:
                try:
                    self.client.close()
                finally:
                    self.client = None
            return {'closed': True}
        if self.client is None:
            raise RuntimeError('Tool has not been initialized')
        if operation == 'sensor.override':
            app.inject_temperature_fault(self.client, parameters['value'])
            return {'sensor': parameters['sensor'], 'value': parameters['value'], 'unit': parameters['unit']}
        if operation == 'state.await':
            if parameters['state'] == 'running':
                return wait_for_running(self.client, timeout=parameters['timeout_s'])
            if parameters['state'] == 'safety_trip':
                return app.wait_for_safety_fault(self.client, self.logger,
                    timeout=parameters['timeout_s'], poll_interval=parameters['poll_interval_s'])
        if operation == 'state.restore':
            app.restore_boiler_state(self.client, self.logger, timeout=parameters['timeout_s'])
            return {'profile': 'operational', 'restart_requested': True}
        raise ValueError(f'Unsupported operation: {operation}')
