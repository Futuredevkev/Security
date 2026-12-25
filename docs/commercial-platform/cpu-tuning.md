# CPU tuning on the two-core laptop

The isolated lab now uses OpenVINO CPU with the bundled SSDLite MobileNet
V2 model. It keeps both synthetic 640 by 480 inputs at 10 fps for recording
and 5 fps for detection. The source loop is encoded once at startup. Each
channel still runs its own FFmpeg reader. No system power setting, Docker
allocation, physical camera setting or production configuration changes.

## Comparison

The Intel i7-6500U has two physical cores and four logical CPUs. Neither
/dev/dri nor /dev/dxg was available in the container. All runs used a
two-core quota and 3 GiB limit. The same moving test pattern ran twice.
The rates below come from seven cached stats samples over 30 seconds.
The CPU column is cgroup CPU seconds divided by elapsed wall seconds.
It excludes the Windows camera probe, observer and broker.

| Profile | Detector | Target fps per channel | Mean cores | Inference ms | Max skipped fps |
| --- | --- | ---: | ---: | ---: | ---: |
| control | TFLite, two threads | 5 | 1.103 | 44.36 to 57.02 | 0.1 |
| single | TFLite, one thread | 5 | 0.965 | 65.47 to 94.56 | 0.5 |
| openvino | OpenVINO CPU | 5 | 0.743 | 23.84 to 32.45 | 0 |
| economy | TFLite, one thread | 2 | 0.551 | 65.52 to 166.26 | 0 |

At 5 fps OpenVINO used about 33% less CPU than the two-thread control.
Peak sampled cgroup memory was 904359936 versus 786522112 bytes including
cache and tmpfs. All three 5 fps runs had 700 decoded frames per channel
in seven finalized segments each. The 2 fps trial had 400 frames per channel.
There were no timestamp gaps or frame count discrepancies. These are short
sequential observations. Background load varied. The earlier phase 11
measurements under contention are not a matched baseline. Switching models
can change accuracy. Validate against ground truth before using either model.
Keep builds and dependency installs outside recording hours when possible.

## Extended OpenVINO run

After 55 seconds of startup, the final Compose configuration passed the
120-second check. All 25 samples per channel reported zero skipped and
dropped fps. Processing ranged from 4.9 to 5.1 fps. Mean NVR CPU was
0.876 cores with a peak sampled cgroup memory of 840806400 bytes.
Inference ranged from 21.84 to 95.94 ms. Both streams had 15 finalized
segments each, including warmup, with 1500 frames and 4400605 bytes per
channel. All adjacent timestamps matched and no frame counts differed.
An in-memory recording trial cannot validate persistent storage. The
physical probe and observer overlapped for part of this run only.

## Repeat or roll back

Follow the [isolation requirements](phase-11.md). Select one profile before
starting the project. Use a fresh container for each comparison. Wait for
healthy status and at least one minute of warmup. Stop the project even
if a check fails. Run the observer in another terminal during sampling.

~~~powershell
$lab = "commercial/deployment/lab/compose.yaml"
$env:LAB_PROFILE = "openvino"
docker compose -p commercialcpu -f $lab up -d --pull never
Get-Content -Raw commercial/deployment/lab/measure.py | docker exec -i commercialcpu-nvr-1 python3 - --seconds 120 --check-fps 5
python -m commercial.deployment.lab.observer
docker compose -p commercialcpu -f $lab down -v
~~~

For the prior detector and rate use economy and --check-fps 2. The optional
check flags samples below 90% of target capture or processing, missing
inference across the window and any reported skips or drops. The 90% floor
is a lab diagnostic choice. These checks do not count every frame. The
recording check separately compares finalized segment timestamps within
1 ms and counts decoded frames at the 10 fps source rate.

## Physical HD WebCam

The owner allowed a separate video-only throughput check while using the
laptop. FFmpeg 9.0.2 used DirectShow, a 64M buffer and a null sink. No
physical frames were displayed, stored, sent to the NVR or analyzed for
identity. No audio was requested. Only run this explicitly with permission.

~~~powershell
python commercial/deployment/lab/webcam.py ffmpeg hd10 --seconds 30
~~~

In ten seconds, hd (MJPEG 1280 by 720 at nominal 30 fps) delivered 171
frames during the control run and 167 with the lab down. Both sd (MJPEG)
and raw (YUY2) at 640 by 360 and nominal 30 fps delivered 167. No buffer
drop warnings appeared. Reducing resolution did not restore 30 fps. The
cause remains unknown. The native hd10 mode (YUY2 1280 by 720 at 10 fps)
delivered 100 frames in ten seconds both with and without the lab running.
It avoids MJPEG decoding at the cost of more uncompressed USB traffic.

During the extended run, hd10 delivered 300 frames in 30 seconds with no
buffer warnings. FFmpeg reported 29.95 seconds elapsed, 31.25 seconds
including process and device setup. The concurrent MQTT observer projected
eight synthetic events, ignored eight duplicates and counted two entries,
two exits and two visits without queue drops or failures. Two coverage gaps
remain in the report. This is a coexistence check. The synthetic counts
were independent of the camera and the object detector.
