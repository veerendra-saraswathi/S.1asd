# System Requirements Specification: Telemetry Gateway

## 3 Requirements

### 3.1 Telemetry

SYS-TLM-001: The system shall carry each drone's position, attitude and status to the
data platform at 10 Hz or faster.

SYS-TLM-002: The system shall deliver 95% of telemetry samples to storage within 500 ms
of the time the drone took them, with up to 100 drones connected.

SYS-TLM-003: The system shall time-stamp each sample with the drone's own clock, and
record which clock it used.

SYS-TLM-004: The system shall not lose telemetry when its link to the data platform drops
for up to 60 s.

### 3.2 Security

SYS-SEC-001: The system shall send telemetry to the data platform only over encrypted
links, as an authenticated client.

SYS-SEC-002: The system shall keep each operating company's telemetry apart from every
other company's.

SYS-SEC-003: The system shall never send a command to a drone.

### 3.3 Operations

SYS-OPS-001: The system shall report whether each drone is armed, so that no software
update starts while a drone is in flight.

SYS-OPS-002: The system shall operate on a ground station with no internet access.

SYS-OPS-003: The ground station shall be housed in a weatherproof case rated IP65.
