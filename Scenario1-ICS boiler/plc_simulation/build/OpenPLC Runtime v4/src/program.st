FUNCTION_BLOCK TempPrinter
  VAR_INPUT
    Temperature : INT;
    WaterLevel : INT;
    OperationalStatus : INT;
    BoilerStatus : INT;
    SimTick : INT;
  END_VAR
  VAR
    first_run : BOOL;
    shm_in_ptr : ULINT;
    shm_out_ptr : ULINT;
  END_VAR

  (* Type definitions *)
  {external
      #define STR_LEN_TYPE int8_t
      #define STR_MAX_LEN 126
      typedef STR_LEN_TYPE __strlen_t;
      // These MUST be packed in their own right, not merely used inside a packed
      // struct: #pragma pack applies to the struct being defined, never to a
      // member type that was already laid out. shm_iec_string_t survived without
      // it only because uint8_t needs no alignment; the wstring uint16_t body
      // forces a padding byte after the length field, making it 254 bytes where
      // Python packs 253 - a one-byte shift that corrupts every later field.
      #pragma pack(push, 1)
      typedef struct {
          __strlen_t len;
          uint8_t body[STR_MAX_LEN];
      } shm_iec_string_t;
      typedef struct {
          __strlen_t len;
          uint16_t body[STR_MAX_LEN];
      } shm_iec_wstring_t;
      #pragma pack(pop)

      #pragma pack(push, 1)
      typedef struct {
          int16_t Temperature;
          int16_t WaterLevel;
          int16_t OperationalStatus;
          int16_t BoilerStatus;
          int16_t SimTick;
      } shm_data_in_t;
      #pragma pack(pop)

      #pragma pack(push, 1)
      typedef struct {
          uint8_t _padding;
      } shm_data_out_t;
      #pragma pack(pop)

  }

  if first_run = false then
      {external
          pid_t pid = getpid();
          void *shm_in_ptr = NULL;
          void *shm_out_ptr = NULL;
          char shm_name[128];
          create_shm_name(shm_name, sizeof(shm_name));

          const char *script_name = "TempPrinter.py";
          const char script_template[] =
              "\n"
              "from enum import IntEnum\n"
              "\n"
              "# This block uses no structures, enumerations or function block instances\n"
              "from multiprocessing import shared_memory\n"
              "from datetime import datetime, timezone, timedelta\n"
              "\n"
              "import struct\n"
              "import time\n"
              "import os\n"
              "\n"
              "def block_init():\n"
              "    print('[BoilerSim] TempPrinter started', flush=True)\n"
              "\n"
              "def block_loop():\n"
              "    timestamp = datetime.now().astimezone().isoformat(timespec=\"milliseconds\")\n"
              "\n"
              "    print(f'[BoilerSim] Tick={timestamp} | Temp={Temperature:3d} °C | Level={WaterLevel:3d}% | OpStatus={OperationalStatus} | BoilerStatus={BoilerStatus}', flush=True)\n"
              "\n"
              "plc_pid = %d\n"
              "\n"
              "# (path, objectPath, kind, offset, size, enumClass) — one row per scalar,\n"
              "# in the order the packed struct declares its fields.\n"
              "_SHM_IN = (\n"
              "    (('Temperature',), (None,), 'h', 0, 2, None),\n"
              "    (('WaterLevel',), (None,), 'h', 2, 2, None),\n"
              "    (('OperationalStatus',), (None,), 'h', 4, 2, None),\n"
              "    (('BoilerStatus',), (None,), 'h', 6, 2, None),\n"
              "    (('SimTick',), (None,), 'h', 8, 2, None),\n"
              ")\n"
              "\n"
              "_SHM_OUT = ()\n"
              "\n"
              "# ===================================================================\n"
              "# OpenPLC shared-memory runtime — fixed, identical in every build.\n"
              "# The layout tables above are the only project-specific part; this\n"
              "# code reads them. Do not edit: it is emitted verbatim by the editor.\n"
              "# ===================================================================\n"
              "_STR_CHARS = 126\n"
              "\n"
              "\n"
              "def _shm_total(layout):\n"
              "    \"\"\"Packed width the layout describes, for the startup size check.\"\"\"\n"
              "    return max((off + size for _p, _o, _k, off, size, _e in layout), default=0)\n"
              "\n"
              "\n"
              "def _shm_get(buf, kind, off):\n"
              "    \"\"\"One field out of the segment.\"\"\"\n"
              "    if kind == 'str':\n"
              "        n = buf[off]\n"
              "        n = max(0, min(n, _STR_CHARS))\n"
              "        return bytes(buf[off + 1:off + 1 + n]).decode('utf-8', errors='ignore')\n"
              "    if kind == 'wstr':\n"
              "        # The prefix counts UTF-16 code units, so the byte slice is twice it.\n"
              "        n = buf[off]\n"
              "        n = max(0, min(n, _STR_CHARS))\n"
              "        return bytes(buf[off + 1:off + 1 + n * 2]).decode('utf-16-le', errors='ignore')\n"
              "    return struct.unpack_from('=' + kind, buf, off)[0]\n"
              "\n"
              "\n"
              "def _shm_put(buf, kind, off, value):\n"
              "    \"\"\"One field into the segment.\"\"\"\n"
              "    if kind == 'str':\n"
              "        body = str(value).encode('utf-8')[:_STR_CHARS]\n"
              "        buf[off] = len(body)\n"
              "        buf[off + 1:off + 1 + _STR_CHARS] = body.ljust(_STR_CHARS, b'\\0')\n"
              "        return\n"
              "    if kind == 'wstr':\n"
              "        # Truncate on a code-unit boundary, never mid-unit. Integer division\n"
              "        # rather than the modulo operator, deliberately: see the note above.\n"
              "        body = str(value).encode('utf-16-le')[:_STR_CHARS * 2]\n"
              "        body = body[:(len(body) // 2) * 2]\n"
              "        buf[off] = len(body) // 2\n"
              "        buf[off + 1:off + 1 + _STR_CHARS * 2] = body.ljust(_STR_CHARS * 2, b'\\0')\n"
              "        return\n"
              "    struct.pack_into('=' + kind, buf, off, value)\n"
              "\n"
              "\n"
              "def _node_get(holder, key):\n"
              "    if isinstance(holder, dict):\n"
              "        return holder.get(key)\n"
              "    if isinstance(key, int):\n"
              "        return holder[key] if key < len(holder) else None\n"
              "    return getattr(holder, key, None)\n"
              "\n"
              "\n"
              "def _node_put(holder, key, value):\n"
              "    if isinstance(holder, dict):\n"
              "        holder[key] = value\n"
              "    elif isinstance(key, int):\n"
              "        # Lists grow to fit, so no length table is needed: the indices in the\n"
              "        # layout are exactly the elements that exist.\n"
              "        while len(holder) <= key:\n"
              "            holder.append(None)\n"
              "        holder[key] = value\n"
              "    else:\n"
              "        setattr(holder, key, value)\n"
              "\n"
              "\n"
              "def _shm_unpack(buf, layout, scope):\n"
              "    \"\"\"Read every field and rebuild the containers into 'scope'.\"\"\"\n"
              "    for path, objpath, kind, off, _size, enum in layout:\n"
              "        value = _shm_get(buf, kind, off)\n"
              "        if enum is not None and enum in scope:\n"
              "            value = scope[enum](value)\n"
              "        holder = scope\n"
              "        for i in range(len(path) - 1):\n"
              "            child = _node_get(holder, path[i])\n"
              "            if child is None:\n"
              "                if isinstance(path[i + 1], int):\n"
              "                    child = []\n"
              "                else:\n"
              "                    cls = objpath[i]\n"
              "                    child = scope[cls]() if cls in scope else None\n"
              "                _node_put(holder, path[i], child)\n"
              "            holder = child\n"
              "        _node_put(holder, path[-1], value)\n"
              "\n"
              "\n"
              "def _shm_pack(buf, layout, scope):\n"
              "    \"\"\"Write every field back out of 'scope'.\"\"\"\n"
              "    for path, _objpath, kind, off, _size, enum in layout:\n"
              "        value = scope.get(path[0]) if isinstance(scope, dict) else None\n"
              "        for key in path[1:]:\n"
              "            value = _node_get(value, key)\n"
              "        if enum is not None:\n"
              "            value = int(value)\n"
              "        _shm_put(buf, kind, off, value)\n"
              "\n"
              "\n"
              "try:\n"
              "    shm_in = shared_memory.SharedMemory(name='%s_in')\n"
              "    shm_out = shared_memory.SharedMemory(name='%s_out')\n"
              "except Exception as e:\n"
              "    print(f'Error on shared memory: {e}')\n"
              "    exit(1)\n"
              "\n"
              "data_size_in = _shm_total(_SHM_IN)\n"
              "data_size_out = _shm_total(_SHM_OUT)\n"
              "\n"
              "# The segment was created with sizeof() of the packed struct the C side\n"
              "# compiled. If the table and that struct disagree, every field after the first\n"
              "# difference is misread — so refuse to start rather than run on a layout that\n"
              "# does not describe the memory. Costs one comparison, once.\n"
              "if data_size_in > shm_in.size or data_size_out > shm_out.size:\n"
              "    print(\n"
              "        'Layout mismatch: table needs '\n"
              "        + str(data_size_in) + '/' + str(data_size_out)\n"
              "        + ' bytes, segment provides ' + str(shm_in.size) + '/' + str(shm_out.size)\n"
              "    )\n"
              "    exit(1)\n"
              "\n"
              "# Outputs start from what the PLC already holds, not from their declarations.\n"
              "# The stub publishes the live values into shared memory when it maps the\n"
              "# segment, so a block that never assigns an output leaves it untouched — and a\n"
              "# RETAIN output survives the restart it exists to survive.\n"
              "_shm_unpack(shm_out.buf, _SHM_OUT, globals())\n"
              "\n"
              "# Initialize block\n"
              "block_init()\n"
              "while True:\n"
              "    try:\n"
              "        os.kill(plc_pid, 0)\n"
              "    except Exception as e:\n"
              "        print('PLC runtime has stopped.')\n"
              "        break\n"
              "\n"
              "    _shm_unpack(shm_in.buf, _SHM_IN, globals())\n"
              "\n"
              "    # Run block\n"
              "    block_loop()\n"
              "\n"
              "    _shm_pack(shm_out.buf, _SHM_OUT, globals())\n"
              "\n"
              "    # Sleep for 100ms\n"
              "    time.sleep(0.1)\n"
              "print('Stopping Python block: TempPrinter')\n"
              "try:\n"
              "    shm_in.close()\n"
              "    shm_in.unlink()\n"
              "    shm_out.close()\n"
              "    shm_out.unlink()\n"
              "except Exception as e:\n"
              "    print(f'Cleanup error: {e}')\n"
              "";

          if (python_block_loader(script_name, script_template, shm_name, sizeof(shm_data_in_t), sizeof(shm_data_out_t), &shm_in_ptr, &shm_out_ptr, pid) < 0)
          {
              printf("an error occurred!\n");
              return;
          }

          SHM_IN_PTR = (uint64_t)shm_in_ptr;
          SHM_OUT_PTR = (uint64_t)shm_out_ptr;

          // Publish the current IEC output values so the Python side can seed
          // from them instead of from its declarations. Shared memory is created
          // zeroed; without this the block's first write-back would overwrite the
          // IEC value (a retained one included) with a default.
      }
      first_run := true;
  else
      {external
          void *shm_in_ptr = (void *)(uint64_t)SHM_IN_PTR;
          if (shm_in_ptr == NULL)
          {
              printf("shm_in_ptr is NULL!\n");
              return;
          }
          void *shm_out_ptr = (void *)(uint64_t)SHM_OUT_PTR;
          if (shm_out_ptr == NULL)
          {
              printf("shm_out_ptr is NULL!\n");
              return;
          }

          shm_data_in_t data_in;
          data_in.Temperature = TEMPERATURE;
          data_in.WaterLevel = WATERLEVEL;
          data_in.OperationalStatus = OPERATIONALSTATUS;
          data_in.BoilerStatus = BOILERSTATUS;
          data_in.SimTick = SIMTICK;
          memcpy(shm_in_ptr, &data_in, sizeof(data_in));

      }
  end_if;
END_FUNCTION_BLOCK

PROGRAM main
  VAR
    PrevStart : INT := 0;
    PrevHeat : INT := 0;
    SimTick : INT := 0;
    SafetyTrip : BOOL := FALSE;
    Printer : TempPrinter;
    Tick : TON;
    HeatingEnabled : BOOL := TRUE;
  END_VAR
  VAR
    TrueTemperature AT %MW16 : INT := 25;
    FaultTemperature AT %MW17 : INT := 25;
    FaultEnable AT %MW18 : INT := 0;
    Start AT %MW0 : INT := 1;
    Heat AT %MW1 : INT := 1;
    WaterLevel AT %MW10 : INT := 50;
    CommandCounter AT %MW14 : INT := 0;
    OperationalStatus AT %MW12 : INT := 1;
    BoilerStatus AT %MW13 : INT := 0;
    Temperature AT %MW15 : INT := 25;
  END_VAR

  (* ── 1. Tick timer: drives one simulation step every 500 ms ─────── *)
  Tick(IN := TRUE, PT := T#500ms);

  IF Tick.Q THEN
      (* Reset the timer for the next period *)
      Tick(IN := FALSE, PT := T#500ms);
      SimTick := SimTick + 1;

      (* Simulated temperature sensor *)

      IF FaultEnable = 1 THEN
          Temperature := FaultTemperature;
      ELSE
          Temperature := TrueTemperature;
      END_IF;

      (* ── 2. Safety interlock ──────────────────────────────────────
         Hard-trip conditions (mimics physical safety relay):
           • Water level critically low  (<10 %)  → dry-run risk
           • Temperature critically high (>120 °C) → overheat
         Once tripped, only a Stop command (Start=0) can reset it.    *)
          IF (WaterLevel < 10) OR (Temperature > 120) THEN

              (* Unsafe condition: activate trip *)
              SafetyTrip := TRUE;

          ELSIF (WaterLevel >= 80)
              AND (Temperature <= 100) THEN

              (* Conditions restored: clear trip *)
              SafetyTrip := FALSE;

          END_IF;

      (* ── 3. Detect command edges & count accepted commands ────────
         CommandCounter increments whenever the SCADA/HMI writes a
         new value to Start or Heat (edge on either register).
         This register is used by the Test Result Aggregator to verify
         that injected Modbus payloads were actually accepted.         *)
      IF (Start <> PrevStart) OR (Heat <> PrevHeat) THEN
          IF CommandCounter >= 32767 THEN
              CommandCounter := 0;
          ELSE
              CommandCounter := CommandCounter + 1;
          END_IF;
      END_IF;
      PrevStart := Start;
      PrevHeat  := Heat;

      (* ── 4. Operational state machine ────────────────────────────
         State encoding in OperationalStatus (%MW12):
           0 = Stopped   – actuators de-energised
           1 = Running   – normal closed-loop operation
           2 = SafetyTrip – interlocked, waiting for operator reset    *)
      IF SafetyTrip THEN
          OperationalStatus := 2;      (* Safety trip – override all *)
          HeatingEnabled    := FALSE;
      ELSIF Start = 1 THEN
          OperationalStatus := 1;      (* Running *)
      ELSE
          OperationalStatus := 0;      (* Stopped *)
          HeatingEnabled    := FALSE;
      END_IF;

      (* ── 5. Heating control (only active when Running) ───────────
         BoilerStatus encoding in %MW13:
           0 = Idle / Not heating
           1 = Heating   – heating element energised
           2 = Cooling   – above setpoint, element off, temp falling  *)
  (* Heating control with automatic temperature regulation *)

      IF (OperationalStatus = 1)
      AND (SafetyTrip = FALSE)
      AND (Heat = 1) THEN

          IF Temperature < 90 THEN
              HeatingEnabled := TRUE;
          ELSIF Temperature >= 100 THEN
              HeatingEnabled := FALSE;
          END_IF;

      ELSE
          HeatingEnabled := FALSE;
      END_IF;

      (* Boiler status *)
      IF HeatingEnabled THEN
          BoilerStatus := 1;

      ELSIF (Temperature > 60)
          AND (OperationalStatus = 1) THEN
          BoilerStatus := 2;

      ELSE
          BoilerStatus := 0;
      END_IF;


      (* ── 6. Physical process simulation (HIL model) ──────────────
         These equations approximate the thermal and hydraulic
         behaviour of the real HIL rig:

         Temperature dynamics:
           • Heating ON  → +3 °C per tick (element power)
           • Heating OFF → -1 °C per tick (ambient loss)
           • Clamp: [15 .. 150] °C

         Water level dynamics:
           • Running     → -1 % per tick (evaporation / outflow)
           • Stopped     → +2 % per tick (refill valve open)
           • Clamp: [0 .. 100] %                                       *)

      (* Temperature update *)
      IF HeatingEnabled THEN
          TrueTemperature := TrueTemperature + 3;
      ELSE
          IF TrueTemperature > 15 THEN
              TrueTemperature := TrueTemperature - 1;
          END_IF;
      END_IF;

      TrueTemperature := LIMIT(15, TrueTemperature, 150);

      (* Water level update *)
      IF OperationalStatus = 1 THEN
          IF WaterLevel > 0 THEN
              WaterLevel := WaterLevel - 1;
          END_IF;
      ELSE
          (* Refill when stopped *)
          IF WaterLevel < 100 THEN
              WaterLevel := WaterLevel + 2;
          END_IF;
      END_IF;
      WaterLevel := LIMIT(0, WaterLevel, 100);

  END_IF; (* END Tick.Q *)

  (* ── 7. Feed live register values into the Python print block ───── *)
  Printer(
      Temperature       := Temperature,
      WaterLevel        := WaterLevel,
      OperationalStatus := OperationalStatus,
      BoilerStatus      := BoilerStatus,
      SimTick           := SimTick
  );
END_PROGRAM


CONFIGURATION Config0

  RESOURCE Res0 ON PLC
    TASK task0(INTERVAL := T#20ms,PRIORITY := 1);
    PROGRAM instance0 WITH task0 : main;
  END_RESOURCE
END_CONFIGURATION
