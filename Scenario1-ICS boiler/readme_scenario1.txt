This scenario requires

A) installation of OpenPlc Editor (https://autonomylogic.com/products/openplc) - ver 4.4 or newer
B) installation of Open Plc Runtime (https://autonomylogic.com/products/runtime) - ver 4 or newer
C) Python runtime for executing the attack

A) Open Plc runtime
1) Edited modbus_slave.json file with following changes
	Parameter	Configured value

	Name	Boiler_demo
	Enabled	Yes
	Protocol	Modbus TCP
	Slave ID	1
	Host / Bind address	0.0.0.0
	Port	502
	Holding registers (MW count)	19
	Runtime IP address	192.168.1.69

Open PlcEditor
1) Import project from plc_simulation to OpenPlc Editor
2) Make sure that OpenPlc Runtime is configured as server for the OpenPlc Editor (Device -> Configuration 
	Device : OpenPlc Runtime v4
	IP address: <the IP address of your Plc Runtime server>
3) Check Servers -> Boiler_demo
	Modbus Sever: Boiler_demo : %MW 19
4) Runtime address : 192.168.1.69, Port 8443 (TCP) ProtocolHTTPS, Authentication:
5) Authentication to sever username and password (maco/123456 used by me; you can made your own, but remember to add them to the python script performing the attack)