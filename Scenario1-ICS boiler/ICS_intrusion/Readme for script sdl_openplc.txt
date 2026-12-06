Readme for script: sdl_openplc.py

This module implements the adapter for OpenPLC, which maps the SDL plan's logical operations to the existing OpenPLC REST and
Modbus functions. It is imported by sdl.py when execution is requested and has no standalone command-line entry.

Function validate() checks the target binding and supported override: temperature in degrees Celsius, represented by an integer 
from 0 to 32767. Connection settings and register mappings come from ics_intrusion.py.

Function perform() dispatches each operation 
1) runtime.prepare authenticates and sends runtime start/status requests. 
2) tool.initialize creates a Modbus connection.
3) sensor.override calls inject_temperature_fault(). 
4) state.await calls either wait_for_running() or wait_for_safety_fault(), according to the required state.
5) state.restore calls restore_boiler_state(), and tool.close closes the connection.

Scenario timeouts and the safety-trip polling interval are passed to these functions.

Each operation returns evidence for the SDL execution report. Recovery requests a boiler restart; the following state.await step verifies that it is running.
Closing the tool closes the Modbus connection without stopping the PLC runtime.

This adapter keeps platform-specific behavior separate from the SDL compiler.
