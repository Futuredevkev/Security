# Capability catalog and equipment checklist

All rows are design plus **simulated, contract-tested** JSON v1 inputs
in this checkout. The test_profiles_and_counter_adapter case enumerates
the state sets and metric extrema. No manufacturer, protocol on a wire,
physical bench, installer, certification or field performance is verified.
A profile describes one protocol, vendor, model, firmware and capability
set. Do not infer a feature from the vendor alone.

Each row uses a local, read-only fictional gateway, the common health
states in [the contract](README.md), receipt age and an opaque source ID.
Power and source columns describe procurement questions, not wiring
instructions. Require a documented interface, supervision interval,
power budget and independent alarm path before purchasing equipment.
No panel or accessory is required for existing camera-only operation.

| Category and capability IDs | Reported state or unit | Candidate source and power to verify | Risk, privacy and additional test |
| --- | --- | --- | --- |
| Perimeter contact, shutter, gate, barrier | open, closed, held_open | Local panel zone, wired loop or battery contact | Never infer closure from silence. Test each door separately and together with shared video. |
| Perimeter vibration, glass, beam | active, clear | Panel or approved detector gateway, supervised supply or battery | Vibration and reflections can be ambiguous. Test nuisance sources and bypass. |
| Interior pir, dual, presence, motion | active, clear | Panel or local radio gateway, battery or supervised supply | Check pets, heat, backlight and crossing zones. No counts or identity. |
| Panel partition, zone, wire | armed/disarmed, alarm/restored/bypass, short/cut | Central with independent backup power | Observe reported states only. Require documented supervision. Never assume resistor values or connect a loop directly. |
| Panel battery, link, heartbeat | percent, percent, valid | Panel or radio diagnostics, backed supply | Check low battery and silent gateway separately. Test supervision_and_low_battery. |
| Video, digital input (video, digital) | active, clear | Camera or NVR, PoE or independent supply | No media. Test video_only_two_views_and_two_doors and sensor_first_and_zone. |
| Camera, recording, obstruction, segment | up/down, blocked/clear, valid | NVR diagnostics on protected storage | Check fresh segments even when heartbeat is live. No frame references outside the installation. |
| Intercom, access | ring/idle, accepted/denied/forced | Local controller with approved power | Exclude PINs, audio, credential IDs and names. Test a forced door with video missing. |
| Mains, ups, network, backup | up, down | UPS and local network monitors on independent power | Check transfer and recovery without exposing addresses. Test crash_in_write. |
| Temperature, storage, retention, backlog, clock | C, percent_free, hours, items, seconds | Cabinet, recorder or gateway monitor | Validate thresholds against the site. Reject wrong units. No filesystem paths or network identifiers. |
| Panic, duress, smoke, gas, fire, flood, emergency | alarm, restored | Independent suitable panel and qualified professional | Preserve independent response. No automatic calls. Test maintenance_critical_and_retirement. |
| Siren, light, relay, lock | on/off, locked/unlocked | Read-only status from an approved controller and separate power | No command path. Never equate an output indication with proof of safe operation. |
| Notification preview | pending, sent, failed, uncertain, cancelled | Local SQLite only | No recipients or messages. Test delivery_and_operator, expiry, delivery_saturation and interrupted_preview. |

Use lowercase IDs as defined by contract.py. The common state set also
permits tamper, fault, alarm and explicit offline reports. Thresholds in
METRICS are synthetic fixtures, not recommendations for real equipment.
A reported held_open event is not a locally inferred timer.

## Adding a model

1. Obtain the exact manual, firmware and a sanitized test vector. Record
   direction, units, reset semantics, clock, supervision, independent
   power, licensing and authentication. Keep compatibility unverified
   until an approved bench run. Evaluate documented ONVIF Events, MQTT,
   official API or SDK separately. RTSP video alone proves no telemetry.
2. For an existing JSON dialect register a smaller Profile. For a new
   dialect implement Adapter.decode and return a validated Signal. Reject
   ambiguous aliases, unknown fields and commands. A functional example
   is CounterPanel in simulator.py. It converts the fictional counter
   field and rejects a simultaneous sequence field.
3. Supply the adapter map when opening every Lab instance. Register the
   profile through an installer, bind an explicit partition and zone,
   and commission a fresh ID when replacing hardware. Reuse the stable
   ID across display-name changes. No router edits are needed for a
   different model reporting existing capabilities.
4. Run the contract test below. Add malformed frames, replay, reset,
   disconnect, power and cross-installation cases for the new dialect.
   A genuinely new measurement needs its own unit, bounds, decision
   rule, documentation and tests.

```sh
python -m unittest sensors.test_lab.TestLab.test_profiles_and_counter_adapter
```

## Costs and release levels

The simulator needs no purchased equipment, messaging plan or cloud
service. Production planning would separately price a supported panel,
appropriate sensors per zone, documented gateway, protective enclosure,
independent power, storage and backups, approved installation labor,
maintenance, testing and optional notification providers. Obtain model
specific quotes and local safety review first. Keep the evidence ladder
separate for each profile, from design through synthetic simulation,
contract checks, physical bench and supervised field acceptance.
