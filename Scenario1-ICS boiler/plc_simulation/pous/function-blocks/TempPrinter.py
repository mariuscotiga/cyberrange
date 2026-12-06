FUNCTION_BLOCK TempPrinter
  VAR_INPUT
    Temperature : int;
    WaterLevel : int;
    OperationalStatus : int;
    BoilerStatus : int;
    SimTick : int;
  END_VAR
from multiprocessing import shared_memory
from datetime import datetime, timezone, timedelta

import struct
import time
import os

def block_init():
    print('[BoilerSim] TempPrinter started', flush=True)

from datetime import datetime
from zoneinfo import ZoneInfo
import os

LOG_FILE = "/c/OpenPLC_Logs/BoilerSim.log"

os.makedirs(os.path.dirname(LOG_FILE), exist_ok=True)

def block_loop():

    timestamp = datetime.now(
        ZoneInfo("Europe/Copenhagen")
    ).isoformat(timespec="milliseconds")

    message = (
        f"[BoilerSim] Time={timestamp} | "
        f"Temp={Temp:3d} °C | "
        f"Level={WaterLevel:3d}% | "
        f"OpStatus={OpStatus} | "
        f"BoilerStatus={BoilerStatus}"
    )

    # Print to console
    print(message, flush=True)

    # Append to log file
    with open(LOG_FILE, "a", encoding="utf-8") as logfile:
        logfile.write(message + "\n")

END_FUNCTION_BLOCK