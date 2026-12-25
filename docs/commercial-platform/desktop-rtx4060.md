# Desktop lab comparison

The local branch codex/desktop-rtx4060 starts at d0bf12281. See the
[laptop measurements](cpu-tuning.md) and [isolation rules](phase-11.md).
This Windows 11 Pro host has a Ryzen 5 7600X (6 cores, 12 threads),
15.2 GiB usable RAM, integrated Radeon graphics and an RTX 4060
(8188 MiB, driver 616.56). Windows and temporary test databases use
the SSD. The checkout is on the HDD. Docker Desktop uses WSL 2.
Other workloads were present. No host tuning or production edits.

## Physical camera

Windows reported one USB Camera. With owner confirmation of an empty
scene, DirectShow delivered 149 frames in about ten seconds at both
720p and 1080p with 30 fps requested. At 720p, separate 30-second runs
delivered 300 frames at 10 fps and 450 at 15 fps. FFmpeg reported 30.10
and 30.27 seconds elapsed respectively. There were no buffer drop warnings.
The laptop delivered 171 HD frames in ten seconds under load and 300 in
30 seconds at 10 fps using YUY2. The desktop device offers only 5 fps
for 720p YUY2, so all desktop runs used MJPEG. Device and scene differ.
Use 10 fps for a conservative test or repeat at 15 fps over a longer
interval. Neither device demonstrated 30 fps.

Repeat only with permission and an empty scene. The probe discards all
video without displaying it, opening audio or feeding the NVR.

~~~powershell
foreach ($mode in "hd","fullhd","usb10","usb15") {
  $seconds = if ($mode -like "usb*") {30} else {10}
  python -m commercial.deployment.lab.webcam ffmpeg $mode --device "USB Camera" --seconds $seconds
}
~~~

## Commercial workloads

The Python 3.11.18 environment used commercial/requirements-test.txt.
Run the following from the checkout with the environment activated.

~~~powershell
python -m unittest discover -s commercial/tests
python -m commercial.insights.benchmark
python -m commercial.sales_benchmark --profiles 1000
python -m commercial.lot_benchmark
~~~

| Synthetic operation | Laptop p95 ms | Desktop p95 ms |
| --- | ---: | ---: |
| Write 100 observations | 71.692 | 29.640 |
| Read 40 days | 292.910 | 49.462 |
| Account | 18.04 | 12.10 |
| Purchase | 54.23 | 23.38 |
| Redemption | 54.75 | 25.39 |
| Approval | 45.74 | 21.12 |
| Report | 29.13 | 19.59 |
| Ranking | 31.34 | 19.54 |

Insights validated 12,625 entries. Sales used 1,000 profiles and two
registers with zero HTTP 503 retries. Expiration and debit at 10,000 lots
took 215.13 and 108.70 ms. These historical references come from
[the phase 9 retest](phase-09.md). Schema, software,
background activity and storage differ. Desktop setup overlapped these
benchmarks. The measurements cannot isolate CPU gains.

Both staff and portal production builds passed with Node 24.16.0 and
npm 11.13.0. The final commercial suite passed 117 tests in 66.804 s.
Dependency consistency, lab Ruff and strict mypy checks passed. Chromium
passed 53 of 54 scenarios across desktop, tablet and mobile on the first
pass. The first desktop setup displayed a connection error and timed out
waiting for the setup form. An isolated retry passed in 5.4 s. The cold
start failure is unresolved. The tests used intercepted requests and
temporary databases. No development server or customer data was needed.

## Reproduce the NVR test

Use the pinned images and loopback-only broker from phase 11. On a trusted
single-user host check that the project name and port 31883 are free.
Use a new project per run or remove the previous one first. With the
commercial Python environment active, run the observer in another terminal
during sampling. Use only the base file for CPU tests. For GPU decoding,
add the NVIDIA override as shown below. This requires Compose with GPU
support and a working NVIDIA container runtime. Only the lab NVR gets
GPU access. The OpenVINO detector stays on CPU in both cases.

~~~powershell
$lab = "commercial/deployment/lab"
$env:LAB_PROFILE = "openvino"
$opts = @("-p","commercial4060","-f","$lab/compose.yaml")
$opts += @("-f","$lab/compose.nvidia.yaml")  # Omit for software decoding
try {
  docker compose @opts up -d --pull never --wait --wait-timeout 1200
  if ($LASTEXITCODE) {throw "Lab startup failed"}
  Start-Sleep 60
  docker exec commercial4060-broker-1 mosquitto_sub -t lab/available -C 1 -W 5
  if ($LASTEXITCODE) {throw "No availability message"}
  Get-Content -Raw "$lab/measure.py" | docker exec -i commercial4060-nvr-1 python3 - --seconds 120 --check-fps 5
  if ($LASTEXITCODE) {throw "Measurement failed"}
} finally {
  docker compose @opts down -v
}
~~~

The probe waits up to five additional minutes for six finalized segments
on each camera. It checks all finalized segments, including warmup. A
missing input fails the run. Use 30 seconds for short comparisons and
set the rate check to 2 for economy. See [the original method](cpu-tuning.md)
for the cached sampling, cgroup and FFprobe definitions.

## Two simulated channels

Both containers used the pinned images from the laptop. The NVR had two
CPU cores and 3 GiB. Two readers played the same synthetic loop at 10 fps.
The table compares seven cached samples over 30 seconds. The last row
was collected immediately after the extended run on the same container.
The NVR CPU value is in average cores. It excludes GPU time.

| Profile | Target fps | Laptop cores | Desktop cores | Laptop inference ms | Desktop inference ms |
| --- | ---: | ---: | ---: | ---: | ---: |
| TFLite control | 5 | 1.103 | 0.335 | 44.36 to 57.02 | 11.83 to 13.01 |
| TFLite single | 5 | 0.965 | 0.344 | 65.47 to 94.56 | 24.22 to 25.39 |
| TFLite economy | 2 | 0.551 | 0.179 | 65.52 to 166.26 | 21.38 to 23.67 |
| OpenVINO | 5 | 0.743 | 0.332 | 23.84 to 32.45 | 3.11 to 4.05 |

Every software decoding run passed both channel checks. Control, single
and economy each had nine finalized segments and 900 frames per channel.
OpenVINO had 21 and 2,100 after the additional 30 seconds. All adjacent
timestamps matched and all frame discrepancies were zero.

During the 120-second OpenVINO test, 25 samples showed 5.0 to 5.1 fps
processing with no skips or drops. Mean NVR CPU fell from 0.876 cores on
the laptop to 0.335 on the desktop (about 62% lower). Inference ranged
from 3.19 to 4.29 ms versus 21.84 to 95.94 ms. Peak sampled memory rose
from 840,806,400 to 1,017,839,616 bytes including cache and tmpfs.
Each channel had 18 finalized segments, 1,800 frames and 5,280,726 bytes
including warmup. The laptop had 15 segments with a shorter warmup.

The first CPU startup under disk contention missed the five-minute
recording readiness deadline. The broker availability probe was early
and timed out. The NVR later reported healthy. Two temporary PowerShell
runner attempts omitted the rate argument and produced no valid samples.
The results above use fresh runs after correcting the invocation and
waiting for health before warmup. Other user services remained active.

## GPU experiment

Both FFmpeg 8.0 readers ran with CUDA on the RTX 4060. The first two
120-second experiments used the base input roles together with global
preset-nvidia. Both failed recording continuity despite zero reported
skips, drops or per-segment frame discrepancies. In the first run, CPU
averaged 0.462 cores, inference was 4.02 to 7.13 ms and the largest
timestamp gaps were 5.172 and 5.148 seconds. The repeat used 0.371 cores
and 3.19 to 4.12 ms. Both channels had 2,000 frames with a maximum gap
of 4 seconds. Overlaps approached 0.96 seconds. These are database time
discontinuities. They do not establish how much unique video was lost.

The optional override in this branch uses separate recording and detection
inputs to investigate that failure. Process inspection confirmed two CUDA
readers and two independent recording readers. It is experimental only.
Over 120 seconds, the NVR averaged 0.389 cores, peaked at 1,551,147,008
sampled bytes and reported 3.44 to 6.12 ms inference. Both channels had
21 segments, 2,100 frames and 6,160,847 bytes. Maximum gaps were 1.748
and 1.189 seconds, with overlaps up to 1.197 seconds. Skips reached
0.3 fps and dropped fps stayed at zero. The split did not pass either.
Host contention varied. These observations cannot identify the root cause.

Keep the CPU default for this workload. Omit the override to roll back.
Before considering GPU deployment, repeat on independent RTSP sources
with synchronized clocks, real storage, a full shift and an independent
timeline. Inspect unique frame content and segment start times under both
idle and busy conditions. This experiment tested video acceleration only.

## MQTT and remaining limits

Frigate reported online and published a 6,125-byte lab/stats message during
the extended software run. An eight-second subscription to lab/+/motion
timed out. The separate MQTT 5 fixture observer projected eight updates,
ignored eight duplicates, recorded zero drops or failures and reported
two entries, two exits, two visits and two coverage gaps. No real person
or physical camera drove those counts. Accuracy, persistent recordings,
simultaneous physical inputs and uninterrupted occupancy remain unverified.
The isolated Compose project was removed after the tests.
