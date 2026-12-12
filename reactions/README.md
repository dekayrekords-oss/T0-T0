# Toto coordinated reactions

300 generated reaction presets: 30 authored emotional families × 10 gesture
motifs, each with distinct rendered face geometry, Binary audio and model-space
head choreography. These are expressive behaviors, not claims of consciousness
or recognition. Binary remains the default; the selected stock voice is untouched.

## Current boundary

Implemented/exported, with the **metadata/eye-accent bridge deployed on Toto**
2026-10-17. The 300 sound WAVs and model head plans are not live physical
reactions. The bridge preserves Claude's original `eye.py`, existing Antigravity
movement and live voice/microphone owners. Nothing in this package opens hardware, plays sound on Toto,
controls its neck/Kinect, moves wheels, activates a laser or clears a fault.

`body_gesture` is an unqualified animation-space plan, not a calibrated joint
command. Every descriptor has `execute:false`, `motion_enabled:false` and an
empty actuator-command list. Model yaw ≤12° and pitch ≤6° are preview bounds,
not accepted physical travel limits. The wheel, chassis and Kinect outputs stay
zero/absent. The five-foot navigation planning budget is unrelated and unchanged.

Alex confirmed on October17 that motorised neck joints are not installed. Do
not ask for controller/servo details again until Alex reports installation.
Before physical integration after installation: identify the real axes/controller and owner,
calibrate coordinates/limits, validate mounted-phone load/cable clearance and
bounded acceleration/stop/watchdog behavior, then perform supervised acceptance.
Do not map a gesture onto the Kinect tilt motor or a wheel controller by inference.

## Use the software

From the Toto workspace:

```sh
python3 -m unittest discover -s reactions -t . -p 'test_*.py'
node reactions/test_gallery.js
python3 -m reactions.export --output output/toto-reactions-preview
```

Export refuses an existing destination. It writes 300 single-play animated PNGs,
300 mono 48 kHz/16-bit WAVs, 300 frame strips, a JSON catalog, SHA-256 manifest,
`SHA256SUMS` covering all payloads plus the manifest (only itself excluded), contact sheets and
an offline `index.html`. Quiet is on by default; sound requires an explicit click.
The browser starts visuals at actual media playback onset, with a bounded silent
fallback if audio cannot start. This is software timing, not acoustic calibration.
Amplitude is bounded to 0.08 in PCM; this is **not** an acoustic loudness guarantee
at any amplifier/mixer setting. No physical sound audition is implied.

## Guarded audio candidate

`audio.voice_output.VoiceOutput.respond(reaction_id="greeting-01")` resolves a
canonical catalog ID through this package's pure PCM renderer. Quiet remains
the default; `quiet=False` is a separate explicit output choice. It shares the
existing VoiceOutput lock, private WAV, fixed sink and owned-child cancellation
path, not an arbitrary file/PCM/model-generated command interface. Reaction IDs
are Binary-only and cannot be combined with the older emotion argument.
Optional monotonic `playback_deadline` is checked after synthesis, immediately
before launch and while playing, subject to process scheduling (not a physical
or real-time stop). The lock is process-local: it does **not**
arbitrate the legacy listener, navigation audio or other processes.

The current uninstalled candidate can additionally use `playback_lease_path`
for a private advisory cross-process lock. The candidate audible listener
requires `--playback-lease`, performs an acquire/release preflight before device
I/O, then reacquires for every response before rendering or claiming output.
Busy, cancelled, expired or unsafe ownership never queues or retries playback.
Only the fixed player deliberately inherits the lock descriptor, retaining it
until that player exits if its parent crashes. Ordinary descriptors are
close-on-exec. This contract assumes cooperating owners and trusted private
paths; it is not a physical stop, malicious same-UID/root defense or strict
filesystem timing bound. The candidate native `TotoAudioController` now routes
PCM and sync/async motifs through the same lease and forwards it to speech.
It retains/reaps optional navigation cues, drops busy cues without queueing,
and no longer stops unrelated audio services or changes mixers on failure.
`close_playback()` permanently closes async admission and reaps owned cues;
it is not a synchronous-speech barrier or guaranteed physical audio stop.
These source changes are NOT installed: existing production owners still use
their old audio code. A missing private runtime directory fails closed; do
not copy this adapter into a live owner without coordinated path provisioning,
matching UID, retained directory/inode lifetime and supervised handover.
The candidate unit retains its private runtime directory across stops, but
all cooperating owners must preserve that same path/inode. No unit is installed.

The **uninstalled** no-motion companion listener now selects local canonical
curiosity/agreement/uncertainty cues for wake/reply/unavailable-navigation
responses. Models cannot select the ID or actuator plans. Output claims reject
altered metadata and duplicates; ASR, chat, render and playback share the same
eight-second post-capture eligibility deadline. This is still half-duplex, not
voice barge-in or a physical stop. The current dashboard/LCD bridge is separate;
these candidate cues are not yet acoustically synchronized to its live events.

All 300 IDs have been exercised through actual PCM/WAV generation with a mocked
player. No speaker/microphone/controller was opened for those tests. Do not
replace the working live listener or run this candidate beside it; current-source
merge, cross-owner coordination and the deferred supervised audition/handover
are still required. Include both `audio/` and `reactions/` at the import root.
The candidate service explicitly supplies this parent as `PYTHONPATH`;
default CLI launch remains inert even without that path. The service unit is
only a candidate and has not been installed or started.

### Claimed conversation presentation seam (not live)

The candidate `NoMotionListener(..., reaction_feedback=True)` now creates a
dedicated, RAM-only `ReactionPublication` using the listener's own monotonic
clock. Default is **false**; the CLI/service has no automatic enablement. Its
`reaction_snapshot()` returns the existing metadata-only LCD envelope, not
transcripts, audio, identity, pose or body plans. `publish_reaction()` resolves
the exact locally selected canonical ID without selecting a second variant.

The original single-use output is claimed immediately before player launch.
Paired trusted-local `VoiceOutput` callbacks recheck the claimed output and
publish only after successful player-process handoff. Invalid/mutated/quiet/
cancelled/late output cannot create a new display event. Launch rejection,
playback failure/cancellation and host close clear the corresponding event;
success allows the short authored animation to expire naturally. A completed
child that crosses the shared deadline is a failed result, not timely playback.
This is process-handoff timing, **not** measured acoustic/display synchrony or a
real-time physical stop. Callback/OS cleanup is best effort.

Software tests carry all300 exact canonical PCM payloads through the claimed
turn and the real LCD overlay renderer, with fake player and clocks. The seam
does not install an HTTP/IPC route or attach to the live dashboard/LCD polling
owner. A future coordinated adapter must poll `reaction_snapshot()` and forward
`None` on cancellation/expiry, preserving receipt-age deduction; it must not
retimestamp old envelopes or create a second display/audio owner. Cross-process
delivery and the deferred human audition remain unaccepted.

The image-rendering test suites additionally need Pillow. Mac tests used11.3.0,
Toto's existing Python3.10 environment has9.0.1, and Lion's Python3.14 initially
had none. Lion tests use Pillow12.3.0 in a private staging venv only; no system or
live-service dependency is installed/changed. A fresh test environment can pin
that version with `python -m pip install --only-binary=:all: Pillow==12.3.0`.
The deadline-completion test uses a synthetic clock, so target rendering speed
cannot expire admission before the test reaches its player handoff.

```python
from reactions.events import reaction_for_event
from reactions.coordinator import ReactionCoordinator
from time import monotonic

coordinator = ReactionCoordinator(monotonic)  # default quiet; not a device driver
reaction = reaction_for_event("greeting", "owner-event-123")
coordinator.start(reaction["id"], event_id="owner-event-123", observed_at_s=monotonic())
preview = coordinator.snapshot()  # display/sound metadata, MODEL pose, no actuation
```

The coordinator example is not the live application. `events.py` accepts
only finite event/family names; it does not interpret arbitrary model instructions.
The coordinator uses one active expression, no queue, one-second event freshness,
bounded replay storage (full rejects, never evicts), quiet/hidden cancellation,
latched faults and fail-closed clock rollback. All timestamps must be the same
trusted monotonic clock domain. It does not preserve replay state across process
restart; integrations must not reload old events into a new session.

A future display/audio owner must honor cancellation and epochs; old async
callbacks must never revive sound/graphics. Poll `snapshot()` during playback,
and explicitly cancel output when it becomes inactive. Returned sound metadata
has zero start delay because the coordinator has already waited for its cue;
exported WAV files instead include their delay for playback from time zero.
Never pass the body plan to hardware until separately accepted; the coordinator
deliberately has no actuator callback or enable-motion API.

## Preview artwork choice — Claude’s original eye animations

Alex selected Claude’s existing body-eye animations instead of the new full-face
drawings. `claude_eye.py` maps the30 reaction families to existing states in the
unchanged `display/eye.py`; `export.py` uses those exact pixels for the gallery
and Android sprite assets, with no replacement face geometry. All300 canonical
IDs, sounds and MODEL-only gestures remain unchanged. They reuse the original
45-state visual vocabulary; do not describe them as300 new Claude animations.
Existing `visuals.py`/full-face artifacts are historical compatibility code,
not the chosen preview renderer. No live display-owner handover is performed.

## Character/LCD integration

`dashboard/companion.py` publishes metadata only when started with
`TOTO_REACTIONS=1`. The default remains off, with the old response shape and no
reaction-package import. Only actual newly accepted Character events publish;
status reads, saved historical state, suppressed duplicate greetings and stale
model replies do not start a reaction. Reset cancels the current lease. This
does not select a new speaking voice, play audio, change memories or drive a joint.

`display/face_runtime.py --reaction-previews` optionally overlays canonical
reaction faces through the existing sole display owner. The existing base face
renderer and hardware driver are unchanged; the overlay expires back to that
base image. Missing/invalid data, HTTP failure, clock rollback and capacity
exhaustion suppress the overlay. Polling does not restart a reaction. Full local
HTTP roundtrip is deducted from the remaining lease; no cross-host clock sync is
assumed. There are no audio/body commands in this metadata envelope.

Toto's live owner uses `eye_runtime.py --reaction-accents`, not the full-face
overlay. `reactions.eye_accents` only touches a scaled 101..113px annulus at
240px output, leaving the central eye and all other pixels unchanged. All 300
variants remain distinct after the LCD's RGB565 colour reduction. Existing
robot-status/obstacle/power overrides cancel the accents and retain their
original graphics. Fixed edge logs show composed/inactive without private
tokens/text. Only the seven existing Character event types currently publish;
future event mappings are not fabricated sensor observations.

Metadata and eye-accent flags **are enabled in the verified production release**
`/usr/local/lib/toto-reactions/20261017-eye-v1`. Full-face previews, reaction
audio and neck actuation remain off/not installed. Do not enable flags alone on
another installation: dashboard and LCD have different working
directories and neither can find the shared package without explicit packaging.
An isolated candidate needs this workspace's `reactions/` package at its import
root, plus `reaction_adapter.py` alongside the LCD runtime. Preserve all existing
Claude display sources and merge against the current deployed dashboard rather
than overwriting it from an older snapshot. Do not use the old eye/LCD installer
to install this candidate; it does not include these dependencies.

For source-only isolated validation (no live service, listener or display):

```sh
PYTHONPATH=dashboard:audio:display:. python3 -m unittest \
  reactions.test_publication display.test_reaction_adapter \
  dashboard.test_reaction_integration display.test_reaction_runtime display.test_face
```

Keep the package root explicitly in `PYTHONPATH` on Toto/Lion too. Importing a
module with a feature flag is not deployment or physical acceptance. Activation
elsewhere requires a verified manifest, current-source merge and coordinated
sole-owner rollout/rollback. Supervised screen/audio acceptance remains pending. Actual neck
choreography needs its separate controller calibration and acceptance above.

Live evidence: one explicitly technical greeting event7 published `greeting-10`;
the existing LCD owner logged composed then inactive, the lease expired and
later reads did not replay it. No speaker, model or motor request was sent. This
is a software/display smoke, not recognition or 300 physically executed gestures.
Root originals are retained at `/var/lib/toto/reaction-rollout.7bjd22x2`.
Rollback is explicit and rejects concurrent edits; use the verified stage's
`reaction_rollout.py --rollback` with that exact backup after checking owners.
