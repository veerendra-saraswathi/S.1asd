# Interface Requirements Specification: Telemetry Gateway

| ID | Requirement |
|---|---|
| IRS-MAV-001 | The gateway shall read MAVLink 1 and MAVLink 2 frames over UDP, TCP or a serial port. |
| IRS-MAV-002 | The gateway shall decode HEARTBEAT, GLOBAL_POSITION_INT, ATTITUDE, SYS_STATUS, SYSTEM_TIME and GPS_RAW_INT messages. |
| IRS-PLT-001 | The gateway shall publish each sample as JSON conforming to telemetry contract v1, on MQTT topic telemetry/v1/{tenant}/{vehicle}, at QoS 1. |
| IRS-PLT-002 | The gateway shall connect to the broker over TLS 1.2 or later, with a username and password of its own. |
| IRS-STS-001 | The gateway shall serve each drone's status, including whether it is armed, as JSON at HTTP GET /vehicles. |
