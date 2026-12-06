from pymodbus.client import ModbusTcpClient
from datetime import datetime, timezone
from contextlib import contextmanager, nullcontext
import csv
from uuid import uuid4
import time
import logging
from pathlib import Path
import requests
import urllib3


# OpenPLC v4: Holding Registers with %QW = 0 
DEVICE_ID = 1  # Request unit ID; ignored by the native OpenPLC v4 TCP server.
MW_BASE_ADDR = 0  # Number of %QW registers preceding the %MW segment.

# MODBUS registers corresponding to OpenPLC v4 %MW addresses 
START_ADDR = MW_BASE_ADDR + 0  # Start AT %MW0
HEAT_ADDR = MW_BASE_ADDR + 1  # Heat AT %MW1
WATER_LEV_ADDR = MW_BASE_ADDR + 10  # WaterLevel AT %MW10
OP_STATUS = MW_BASE_ADDR + 12  # OpStatus AT %MW12
TEMP_ADDR = MW_BASE_ADDR + 15  # Temperature AT %MW15
FAULT_TEMP_ADDR = MW_BASE_ADDR + 17  # FaultTemperature AT %MW17
FAULT_ENABLE_ADDR = MW_BASE_ADDR + 18  # FaultEnable AT %MW18

FAULTY_TEMP = 180  # Simulated fault temperature value

TEST_TIMEOUT_SECONDS = 50
RECOVERY_TIMEOUT_SECONDS = 10

# credentials fro conencting to the OpenPLC REST API
USERNAME = "maco"
PASSWORD = "123456" 

POLL_INTERVAL_MILISECONDS = 0.01  # Polling interval for reading the temperature register: 10ms

# connection params
RUNTIME_IP = "192.168.1.69"
PORT_REST = 8443
BASE_URL = "https://"+RUNTIME_IP+":"+str(PORT_REST)+"/api"

LOG_FILE = Path(__file__).with_name("ics_intrusion.log")
TIMING_FILE = Path(__file__).with_name("ics_intrusion_timings.csv")
ORCHESTRATION_PHASES = (
    "orchestration_logic", "runtime_stop_request", "runtime_stop_verification",
)


class RunTimings:
    """Record elapsed phases, including failed attempts and nested spans."""

    def __init__(self):
        self.run_id = uuid4().hex
        self.started_at_utc = datetime.now(timezone.utc).isoformat()
        self.rows = []
        self.stack = []
        self.parents = {}

    @contextmanager
    def measure(self, phase):
        parent = self.parents.get(phase, self.stack[-1] if self.stack else "")
        self.stack.append(phase)
        status, error_type = "success", ""
        started = time.perf_counter_ns()
        try:
            yield
        except BaseException as exc:
            status = "interrupted" if isinstance(exc, KeyboardInterrupt) else "failed"
            error_type = type(exc).__name__
            raise
        finally:
            elapsed_ns = time.perf_counter_ns() - started
            self.stack.pop()
            self.rows.append({
                "run_id": self.run_id,
                "started_at_utc": self.started_at_utc,
                "phase": phase,
                "parent_phase": parent,
                "elapsed_ms": elapsed_ns / 1_000_000,
                "status": status,
                "error_type": error_type,
            })

    @contextmanager
    def aggregate(self, phase, components, parent="total_run"):
        """Sum separate timed components without timing the work between them."""
        first_row = len(self.rows)
        previous_parents = self.parents.copy()
        self.parents.update({component: phase for component in components})
        try:
            yield
        finally:
            self.parents = previous_parents
            rows = [row for row in self.rows[first_row:] if row["phase"] in components]
            failures = [row for row in rows if row["status"] != "success"]
            complete = all(sum(row["phase"] == name for row in rows) == 1 for name in components)
            if failures:
                status = failures[0]["status"]
                error_type = failures[0]["error_type"]
            else:
                status = "success" if complete else "incomplete"
                error_type = ""
            self.rows.append({
                "run_id": self.run_id,
                "started_at_utc": self.started_at_utc,
                "phase": phase,
                "parent_phase": parent,
                "elapsed_ms": sum(row["elapsed_ms"] for row in rows),
                "status": status,
                "error_type": error_type,
            })

    def report(self, logger, path=None):
        path = TIMING_FILE if path is None else Path(path)
        for row in self.rows:
            logger.info("TIMING run=%s phase=%s elapsed_ms=%.3f status=%s",
                        self.run_id, row["phase"], row["elapsed_ms"], row["status"])
        if not self.rows:
            return
        try:
            with path.open("a", newline="", encoding="utf-8") as output:
                writer = csv.DictWriter(output, fieldnames=list(self.rows[0]))
                if output.tell() == 0:
                    writer.writeheader()
                writer.writerows(self.rows)
        except OSError:
            logger.exception("Could not save timing CSV to %s", path)
        else:
            logger.info("Timing results saved to %s (run=%s)", path, self.run_id)


def measure_phase(timings, phase):
    return timings.measure(phase) if timings is not None else nullcontext()

def getloggger():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        handlers=(
            logging.FileHandler(LOG_FILE, encoding="utf-8"),
            logging.StreamHandler(),
        ),
    )
    logger = logging.getLogger(__name__)
    return logger

def logTimestamp(message, logger):
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
    log_message = f"{timestamp} {message}"
    print(log_message)
    logger.info(log_message)

def boilerTest(logger, timings=None):
    client = None
    try:
        with measure_phase(timings, "tool_initialization"):
            client = ModbusTcpClient(RUNTIME_IP, port=502)
            logTimestamp("Start connecting to server ...", logger)
            if not client.connect():
                raise ConnectionError("Cannot connect to simulator")
        with measure_phase(timings, "baseline_verification"):
            prepare_boiler(client, logger, timings)
        run_boiler_test(client, logger, timings)
        with measure_phase(timings, "recovery_verification"):
            wait_for_boiler_running(client)
    finally:
        if client is not None:
            client.close()


def read_boiler_state(client):
    result = client.read_holding_registers(MW_BASE_ADDR, count=19, device_id=DEVICE_ID)
    if result.isError():
        raise RuntimeError("Could not read PLC state for verification")
    if len(result.registers) < 19:
        raise RuntimeError("PLC state response contained fewer than 19 registers")
    registers = result.registers
    return {
        "start": registers[START_ADDR - MW_BASE_ADDR],
        "heat": registers[HEAT_ADDR - MW_BASE_ADDR],
        "water_level": registers[WATER_LEV_ADDR - MW_BASE_ADDR],
        "operational_status": registers[OP_STATUS - MW_BASE_ADDR],
        "temperature": registers[TEMP_ADDR - MW_BASE_ADDR],
        "true_temperature": registers[16],
        "fault_enabled": registers[FAULT_ENABLE_ADDR - MW_BASE_ADDR],
    }


def boiler_is_ready(state):
    return (
        state["start"] == 1 and state["heat"] == 1
        and state["operational_status"] == 1 and state["fault_enabled"] == 0
        and 10 <= state["water_level"] <= 100
        and 15 <= state["temperature"] <= 120
    )


def wait_for_boiler_running(client, timeout=10):
    deadline = time.monotonic() + timeout
    last_state = None
    while time.monotonic() < deadline:
        last_state = read_boiler_state(client)
        if boiler_is_ready(last_state):
            return last_state
        time.sleep(0.1)
    raise TimeoutError(
        f"PLC did not reach running state with fault disabled; last state={last_state}"
    )


def prepare_boiler(client, logger, timings=None, evidence=None):
    """Clear a previous trip before injecting a new fault into the simulator."""
    state = read_boiler_state(client)
    needs_recovery = not boiler_is_ready(state)
    if evidence is not None:
        evidence["state_before_preparation"] = state
        evidence["baseline_recovery_performed"] = needs_recovery
    if not needs_recovery:
        return state

    logger.info("Preparing boiler before injection; current state=%s", state)
    with measure_phase(timings, "baseline_recovery"):
        restore_boiler_state(client, logger)
    return wait_for_boiler_running(client)


# This function is used to run the boiler test, simulating a temperature fault and verifying the operational status of the boiler.
# It also handles recovery after the test.
# The function takes a ModbusTcpClient instance and a logger as parameters.
def run_boiler_test(client, logger, timings=None):
    logTimestamp("Connected to server ... start intrusion simulation ... ", logger)

    try:
        with measure_phase(timings, "fault_injection"):
            inject_temperature_fault(client, FAULTY_TEMP)
        with measure_phase(timings, "fault_detection"):
            wait_for_safety_fault(client, logger)


    except BaseException:
        # Preserve the test failure if recovery also fails.
        try:
            with measure_phase(timings, "state_recovery"):
                restore_boiler_state(client, logger)
        except Exception:
            logger.exception("Recovery failed after the test was interrupted or failed")
        raise
    else:
        with measure_phase(timings, "state_recovery"):
            restore_boiler_state(client, logger)
        logTimestamp("Intrusion simulation finished", logger)


def inject_temperature_fault(client, value):
    """Apply the temperature override; the caller owns recovery."""
    result = client.write_register(FAULT_TEMP_ADDR, value, device_id=DEVICE_ID)
    if result.isError():
        raise RuntimeError("Temperature write failed")
    result = client.write_register(FAULT_ENABLE_ADDR, 1, device_id=DEVICE_ID)
    if result.isError():
        raise RuntimeError("Fault activation failed")


def wait_for_safety_fault(client, logger, timeout=None, poll_interval=None):
    timeout = TEST_TIMEOUT_SECONDS if timeout is None else timeout
    poll_interval = POLL_INTERVAL_MILISECONDS if poll_interval is None else poll_interval
    logTimestamp("Simulated temperature fault activated ... ", logger)
    test_deadline = time.monotonic() + timeout
    while True:
        if time.monotonic() >= test_deadline:
            raise TimeoutError("Safety fault was not detected before the test timeout")
        result = client.read_holding_registers(OP_STATUS, count=4, device_id=DEVICE_ID)
        if result.isError():
            logger.error("Readout failed")
            raise RuntimeError("Readout failed")
        if len(result.registers) < 4:
            raise RuntimeError("Readout returned fewer than four registers")
        operational_status, temperature = result.registers[0], result.registers[3]
        logTimestamp(f"TEMP_ADDR ({TEMP_ADDR}) = {temperature} and OP_STATUS ({OP_STATUS}) = {operational_status}", logger)
        if operational_status == 2:
            logTimestamp("Operational status is 2, indicating a safety fault condition.", logger)
            return {"state": "safety_trip", "temperature": temperature}
        time.sleep(poll_interval)


def write_register_checked(client, address, value):
    result = client.write_register(address, value, device_id=DEVICE_ID)
    if result.isError():
        raise RuntimeError(f"Failed to write register {address} to {value}")

def restore_boiler_state(client, logger, timeout=None):
    timeout = RECOVERY_TIMEOUT_SECONDS if timeout is None else timeout
    logger.info("Starting boiler recovery")

    # Stop via Start (%MW0), not Heat (%MW1). With Start still set,
    # the PLC returns to Running (1) after clearing the trip, never Stopped (0).
    # Restore recovery conditions: disable fault and raise water level to 82 -> any value above 80 degrees and below 100 degrees is acceptable.

    # we could also restore the temperature to 25 degrees, but we are not enforcing a specific physical state, just that the boiler is running
    #  and ready for testing.
    recovery_errors = []
    for address, value in (
        (START_ADDR, 0),
        (FAULT_TEMP_ADDR, 25),
        (FAULT_ENABLE_ADDR, 0),
        (WATER_LEV_ADDR, 82),
    ):
        try:
            write_register_checked(client, address, value)
        except Exception as exc:
            logger.error("Recovery write failed for register %s: %s", address, exc)
            recovery_errors.append(exc)

    if recovery_errors:
        raise RuntimeError("Failed to restore boiler registers") from recovery_errors[0]

    recovery_deadline = time.monotonic() + timeout
    last_status = None

    # Wait for the safety trip to clear (operational status to become 0)
    while True:
        if time.monotonic() >= recovery_deadline:
            raise TimeoutError(
                f"Recovery failed: safety trip did not clear within "
                f"{timeout} seconds; OP_STATUS register "
                f"{OP_STATUS} last value was {last_status}, expected 0"
            )
        result = client.read_holding_registers(
            OP_STATUS, count=1, device_id=DEVICE_ID
        )

        if result.isError():
            raise RuntimeError("Failed to read operational status during recovery")
        status = result.registers[0]
        if status != last_status:
            logger.info("Recovery: OP_STATUS (%s) = %s", OP_STATUS, status)
        last_status = status
        if status == 0:
            logTimestamp("Safety trip cleared", logger)
            break

        time.sleep(0.1)

    # Restore the desired initial physical conditions
    write_register_checked(client, WATER_LEV_ADDR, 25)
    write_register_checked(client, FAULT_TEMP_ADDR, 25)

    # Enable heating, then restart the boiler.
    write_register_checked(client, HEAT_ADDR, 1)
    write_register_checked(client, START_ADDR, 1)

    logTimestamp("State restored", logger)


def getHeaders(logger):

    urllib3.disable_warnings(
        urllib3.exceptions.InsecureRequestWarning
    )

    response = requests.post(
        f"{BASE_URL}/login",
        json={
            "username": USERNAME,
            "password": PASSWORD
        },
        verify=False,
        timeout=10
    )
    response.raise_for_status()
    try:
        login_data = response.json()
    except ValueError as exc:
        raise RuntimeError("OpenPLC login returned invalid JSON") from exc

    token = login_data.get("access_token") if isinstance(login_data, dict) else None
    if not isinstance(token, str) or not token.strip():
        raise RuntimeError("OpenPLC login did not return a valid access_token")

    logger.info("OpenPLC login successful; access token received")
    headers = {
        "Authorization": f"Bearer {token}"
    }

    return headers

# this method is used to instrument the OpenPLC REST API for starting, stopping, or checking the status of the PLC.
# it takes the headers for authentication, a startFlag indicating the action to perform, and a logger for logging purposes.
# the method uses the OpenPLC's REST interface to send the appropriate request based on the startFlag value (start, status and stop).
def instrument_tool(headers_url, startFlag, logger, command_timeout=10):
    if startFlag not in {"start", "stop", "status"}:
        raise ValueError("startFlag must be 'start', 'stop', or 'status'")

    logger.info(f"Instrumenting tool for flag: {startFlag}")

    endpoint = {"start": "start-plc", "stop": "stop-plc", "status": "status"}[startFlag]
    accepted = {
        "start": {"START:OK", "START:ERROR_ALREADY_RUNNING"},
        "stop": {"STOP:OK", "STOP:ERROR_ALREADY_STOPPED"},
    }
    deadline = time.monotonic() + command_timeout
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError(f"OpenPLC {startFlag} command remained busy for {command_timeout} seconds")
        response = requests.get(
            f"{BASE_URL}/{endpoint}",
            headers=headers_url,
            verify=False,
            timeout=min(10, remaining),
        )
        response.raise_for_status()
        result = response.json()
        if startFlag == "status":
            break
        status = result.get("status") if isinstance(result, dict) else None
        if status == "COMMAND:BUSY":
            logger.info("OpenPLC is busy; retrying %s command", startFlag)
            time.sleep(min(0.2, max(0, deadline - time.monotonic())))
            continue
        if status not in accepted[startFlag]:
            raise RuntimeError(f"OpenPLC rejected {startFlag} command: {result}")
        break

    print(result)
    logger.info(f"Finished instrumenting for flag: {startFlag}")
    return result


def wait_for_runtime_state(headers, logger, expected, timeout=10):
    """A command response acknowledges a request; status confirms completion."""
    deadline = time.monotonic() + timeout
    last_response = None
    while time.monotonic() < deadline:
        last_response = instrument_tool(headers, "status", logger)
        status = last_response.get("status") if isinstance(last_response, dict) else None
        if isinstance(status, str) and status.strip().upper() in {expected, f"STATUS:{expected}"}:
            return last_response
        time.sleep(0.1)
    action = "start" if expected == "RUNNING" else "stop"
    raise TimeoutError(f"PLC runtime did not {action} within {timeout} seconds; response={last_response}")


def wait_for_runtime_running(headers, logger, timeout=10):
    return wait_for_runtime_state(headers, logger, "RUNNING", timeout)


def wait_for_runtime_stopped(headers, logger, timeout=10):
    return wait_for_runtime_state(headers, logger, "STOPPED", timeout)



def main():
    logger = getloggger()
    timings = RunTimings()
    results = {"started_test": None, "status_test": None, "finished_test": None}
    try:
        with timings.aggregate("orchestration", ORCHESTRATION_PHASES), timings.measure("total_run"):
            with timings.measure("orchestration_logic"):
                with timings.measure("authentication"):
                    headers_url = getHeaders(logger)
                with timings.measure("runtime_start_request"):
                    results["started_test"] = instrument_tool(headers_url, "start", logger)
                with timings.measure("runtime_status_request"):
                    results["status_test"] = wait_for_runtime_running(headers_url, logger)

            with timings.measure("scenario_execution"):
                boilerTest(logger, timings)

            with timings.measure("runtime_stop_request"):
                results["finished_test"] = instrument_tool(headers_url, "stop", logger)
            with timings.measure("runtime_stop_verification"):
                results["stopped_status"] = wait_for_runtime_stopped(headers_url, logger)

    except KeyboardInterrupt:
        logger.info("Intrusion simulation stopped by user")
    except Exception:
        logger.exception("Intrusion simulation failed")
        raise
    finally:
        timings.report(logger)

    return results


if __name__ == "__main__":

    main()
