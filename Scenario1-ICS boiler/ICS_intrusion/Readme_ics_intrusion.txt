Readme for script: ics_intrusion.py

This script performs one simulated boiler fault-injection test and provides the reusable functions called by the experiment runner and SDL adapter.

main() authenticates with the OpenPLC REST API, obtains a bearer token, starts the runtime, and checks its status. boilerTest() opens a Modbus TCP connection.
Remember that, before executing this script, you need to:
1) start the Open Plc Runtime
2) start the Open Plc Editor
3) load the \plcSimulation project in the Open Plc Editor
4) run the plc logic in the Open Plc Editor - confirm this by readouts of temp values, operational status and water level in the Open Plc Runtime window
 
Attack phase:
run_boiler_test() writes the configured fault temperature (currently 180) to the fault-temperature register and enables the simulated sensor override.
It then polls the operational-status register until safety-trip status 2 is observed or the test times out.

Recovery phase:
Recovery stops the boiler, disables the override, resets the fault temperature, and raises the water level so the safety trip can clear. After observing stopped status 0, it restores the configured water level and requests a restart.
Recovery is also attempted after an injection or observation failure. The Modbus connection is closed, and main() stops the runtime on successful completion.

RunTimings records elapsed milliseconds, nested phases, and failures. 
Results are logged to ics_intrusion.log and appended to ics_intrusion_timings.csv.
Parent timings include their child timings. main() returns the start, status, and stop API responses as started_test, status_test, and finished_test.

How to run the script : python ics_intruysion.py
