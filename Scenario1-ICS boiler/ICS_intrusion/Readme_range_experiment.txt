range_experiment.py

Readme for script: range_experiment.py

This script automates repeated trials using the injection and recovery functions in ics_intrusion.py.
It currently defaults to 20 sequential trials, but the number is configurable.

For each trial:
1) run_trial() authenticates, starts and checks the runtime, and connects through Modbus. 
2) wait_for_running() checks that the boiler is running, heating is requested, fault injection is disabled, and temperature and water level are within
 the accepted ranges. The script records this initial state, executes the injection test, and verifies the recovered running state.
  It then closes the connection and requests a runtime stop. API responses are recorded as started_test, status_test, and finished_test.

In run_experiment() we assign a unique ID to each trial and then save the results after every attempt. The batch stops at the
 first failure or interruption. 
Its new output directory contains manifest.json, timings.csv, trials.jsonl, summary.json, and timing_report.txt.
summarize() retains counts, mean, median, and p95 durations for individual phases. The console and timing_report.txt
show means in two steps: orchestration logic (authentication, start request, status request) and scenario execution
(tool initialization, baseline verification, fault injection, fault detection, state recovery, recovery verification).
This breakdown uses the same complete successful trials for every mean. Each step includes its component times
and any remaining time within the step. The runtime stop request and remaining outer time are reported separately.

Starting states are checked and recorded. (they are not required to be identical).
Nested timing totals overlap and must not all be added together.

How to run the script : python range_experiment.py --runs 20 --output experiment_new
