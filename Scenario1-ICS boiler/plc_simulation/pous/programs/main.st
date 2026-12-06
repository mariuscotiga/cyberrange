PROGRAM main
  VAR
    PrevStart : int := 0;
    PrevHeat : int := 0;
    SimTick : int := 0;
    SafetyTrip : bool := FALSE;
    TrueTemperature AT %MW16 : INT := 25;
    FaultTemperature AT %MW17 : INT := 25;
    FaultEnable AT %MW18 : INT := 0;
    Printer : TempPrinter;
    Start AT %MW0 : INT := 1;
    Heat AT %MW1 : INT := 1;
    WaterLevel AT %MW10 : INT := 50; 
    Tick : TON;
    CommandCounter AT %MW14 : INT := 0;
    OperationalStatus AT %MW12 : INT := 1;
    HeatingEnabled : BOOL := TRUE;
    BoilerStatus AT %MW13 : INT := 0;
    Temperature AT %MW15 : INT := 25;
END_VAR

(* ── 1. Tick timer: drives one simulation step every 500 ms ─────── *)
Tick(IN := TRUE, PT := T#500ms);

IF Tick.Q THEN
    (* Reset the timer for the next period *)
    Tick(IN := FALSE, PT := T#500ms);
    SimTick := SimTick + 1;

    (* Simulated temperature sensor - this is specially designed for my intrusion
     I chose to overwrite a parallel register to allow the PLC logic to continue behind the scenes. This would help me restore the state in the end.*)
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
       These equations approximate the thermal and hydraulic behaviour of the real HIL rig:

       Temperature dynamics:
         • Heating ON  → +3 °C per tick (element power)
         • Heating OFF → -1 °C per tick (ambient loss)
         • Temp Variation: [15 .. 150] °C

       Water level dynamics:
         • Running     → -1 % per tick (evaporation or outflow)
         • Stopped     → +2 % per tick (refill valve open)
         • Water level Variation: [0 .. 100] %                                       *)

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