# Phase 11 | Isolated video and observer rehearsal

## Reproduction

For the current default and comparisons see the [CPU follow-up](cpu-tuning.md).
Set `$env:LAB_PROFILE = "economy"` for the original 2 fps configuration.

Use a trusted single-user test host. The disposable broker accepts anonymous
loopback clients on TCP 31883. Never connect this lab to a store or use
production credentials. The NVR has an internal network, no published ports,
no camera devices and no persistent media. Use the two image digests in the
Compose file. Prepare the commercial test environment from phase 2.
Run from the checkout in PowerShell. Allow startup and at least three
completed segments on each channel before sampling. Always tear down the
dedicated project, including after a failed probe.

~~~powershell
$lab = "commercial/deployment/lab/compose.yaml"
docker compose -p commercial11 -f $lab up -d --pull never
docker exec commercial11-broker-1 mosquitto_sub -t lab/available -C 1 -W 5
python -m commercial.deployment.lab.observer
Get-Content -Raw commercial/deployment/lab/measure.py | docker exec -i commercial11-nvr-1 python3 -
docker compose -p commercial11 -f $lab down -v
~~~

## Generated input and measured results

Docker Desktop ran Frigate aa063a2 and Mosquitto 2.1.4. Two copies of a
30-second H.264 loop at 640 by 480 and 10 fps moved a small color pattern
over a gray field. Full-frame color motion initially produced zero reported
inference. The revised pattern exercised CPU inference. Each trial sampled
cgroup v2 and the cached stats API seven times at five-second intervals.
The stats fields are capture, processing, detection, skipped and dropped
fps, followed by inference milliseconds. Memory includes cache and tmpfs.
CPU covers the NVR container only, limited to two cores and 3 GiB.

| Detect rate and CPU threads | Mean cores | Sampled memory bytes | Inference ms | Skipped fps across cameras | Finalized per camera |
| --- | --- | --- | --- | --- | --- |
| 5 fps, 2 threads | 2.00 | 795787264 to 799526912 | 107.77 to 313.30 | 1.9 to 3.5 | 5 segments, 50 s, 500 frames, 1465223 bytes |
| 2 fps, 1 thread (economy) | 1.59 | 778424320 to 800333824 | 618.21 to 825.62 | 1.2 to 1.7 | 4 segments, 40 s, 400 frames, 1170386 bytes |

Both runs had zero dropped fps in the samples. Adjacent database timestamps
matched exactly and FFprobe decoded the expected frame counts per segment.
This does not establish unique frame content or continuous disk persistence.
The second trial overlapped dependency preparation. Host contention and
different settings prevent a controlled speed comparison. Neither trial
establishes sufficient detection capacity. Repeat on target storage and
hardware with acceleration, independent streams and a sustained load.

The broker reported Frigate online. A short motion topic probe timed out.
A separate MQTT 5 publisher sent ABBA updates for two fictitious tracks
on fixture/events. Two observer runs each projected eight updates, suppressed
eight duplicates, reported zero drops or failures and returned two entries,
two exits and two visits through the authenticated API. Each report also
showed two gaps, so continuous occupancy is unverified. No person event
from the detector drove those counts. Repeat with known authorized ground
truth, camera and broker interruptions, restart and an independent count.

## Physical input

Windows listed only HD WebCam as present and healthy. The owner reported
the USB camera inoperative and confirmed an empty scene for the HD test.
FFmpeg 9.0.2 with DirectShow video only decoded to the null sink. The default
buffer overflowed with 229 frames in 10.03 seconds of media. A second run
with 64M reported MJPEG 1280 by 720 at nominal 30 fps, 301 frames in
10.03 seconds of media, 14.44 seconds elapsed and zero frame-drop warnings.
This is below real-time decoding speed. No audio, images or video were saved.
Only repeat with a confirmed empty scene and normal OS permissions.

~~~powershell
ffmpeg -hide_banner -nostdin -nostats -rtbufsize 64M -f dshow -i 'video=HD WebCam' -an -t 10 -fps_mode passthrough -f null -
~~~

The physical camera was separate from Docker. Dual capture, physical NVR
ingest, real-time latency and ground truth remain open.
