# V15 — direct lead-screw charging probe

A beltless replacement for V14's probe drive. A small external-linear stepper rotates its integral screw; the captured POM nut pulls a carriage, and the carriage pushes/pulls the existing probe through its D-shaped guide. The probe does not rotate. The separate servo opens the door first and closes it after full retraction.

- Probe length including exposed barrel plug: **152.4 mm / 6 inches**.
- Translation: **63.9 mm**; stowed tip 6 mm inside the shell; extended tip 57.9 mm outside it.
- Motor: StepperOnline **8E11S0244AC3-150RS**, 20 × 20 × 30 mm maximum body; integral Ø3.5 × 150 mm screw, 2 mm lead/revolution; included POM nut.
- Motor axis sits 36 mm alongside the probe, 40 mm below the top plate. Motor cradle attaches to the underside through four slotted M3 holes. Supplied 4 mm-deep panel-support bars are represented in the clearance checks.
- No belt, pulley, idler, tensioner, shaft coupler or separate thrust-bearing stack.
- Existing V14 close-wall position, six-inch probe, rotary hatch, socket and shell aperture are retained. This is a **drive conversion**, not a new wall design.

## What improved

The integral screw avoids a separate shaft alignment/coupler operation. Positive front/rear motor capture carries the axial reaction. The tie-bolt rear plate has 1 mm of take-up for bodies measuring 29–30 mm; shorter bodies need a measured spacer, not extra tightening. The removable nut cap traps the nut flange without tightening against it; three M2 bolt shanks stop nut rotation through the flange's larger holes. Nominal float is 0.5 mm radially and 0.3 mm total axially, allowing small alignment errors. This is deliberate clearance, not a zero-backlash mechanism.

The D-shaped guide carries probe alignment and anti-rotation. The screw should supply axial force, not support the probe's weight. The motor mount has ±2 mm lateral adjustment slots; shim vertically if the physical screw/guide axes are not parallel. Do not pull a misaligned assembly straight with its fasteners.

The V15 full travel check also exposed interference between the old servo-mount corner and the decorative probe head. V15 D5/D6 remove that corner and use the upper-inner plus two outer M2 screws (three total), in revised positions. The screw heads are recessed at the front and nuts accessible at the rear. The two plate holes move to Y=0 in the local drawing so their M3 hardware clears the M2 clamp screws. They include an 11.3 mm-radius clearance envelope around the 10.5 mm-radius head.

## Mechanical fit kit

![Beltless extension and door](../../previews/dock.png)

Use the [17 drive and hatch prints](generated/print_stl/), [45 carried-over files](retained/print_stl/) and matching [STEP components](retained/step/). The [print queue](../../PRINT_INDEX.csv) separates gauges and installed parts. The [assembled drive](generated/step/) includes stowed and extended references.

1. Match the [parts](BOM/PARTS.csv), [new fasteners](BOM/FASTENERS.csv) and [carried-over hardware](BOM/RETAINED.csv). The new sheet's carriage bolt and retained set refer to the detailed rows in the latter. Do not duplicate them.
2. Test the C1/C2 guide and barrel, C4/C5 hatch journal and C6/C7 nut and motor gauges. Check the T1 template against an inert mock panel. The retired belt drive, idler, bearing gauge C3 and original servo clamp do not belong to this build.
3. Lay out all 37 WALL parts with the revised WALL_RETURN_2. Match each pair, axis and center in the [52-joint schedule](BOM/WALL_JOINTS.csv). Trial hardware is 50 M3 × 25, two M3 × 30, 52 nuts and 104 washers. Leave loose until the wall, arch, feet and crown align. Do not add the retired rear hatch cover.
4. Place S1 and S3 on opposite faces of the 12 mm wall with S2 captured inside. Trial the four separate M3 × 30 socket fixings. Verify the S3 flange clears the crown strap. Measure the stock base, actual port center and cable exit before altering any donor part.
5. Fit D1 to the mock shell, locate D2 in the journal and retain with D3. Check the supplied horn against the D2 slots and center screw access. Follow the revised D5/D6 clamp sequence below. Hand-check the full blade path before fitting D7. Keep the plug and socket inert.

The exported kit supports assembly from supplied parts. Full generator reruns require earlier workshop sources. Electrical integration, charging and powered motion remain unqualified.

## Build and assembly

1. Print C6 nut-cage and C7 motor-boss coupons first. Check the supplied motor and nut against the saved drawing. Use the supplied POM nut, not a printed thread.
2. Fit the motor into L3. Orient its cable exit into the open rear side. Fit L4 with four M3×45 screws and M3 nuts; its four tie bolts let the rear plate seat against the motor before the cradle. Tighten evenly only enough to retain the motor. The end faces, not friction alone, react axial loads. Verify no connector or lead is trapped. Leave a cable strain-relief loop.
3. Thread the supplied nut onto the screw with its tubular stem pointing toward the motor. Place its flange in L1; fit L2 and three M2×12 button-head screws with M2 nuts in the rear recesses. The cap must seat against the printed cage shoulder, leaving the POM flange loose. The screw shanks pass through the nut's Ø3.17 holes as loose anti-rotation keys. Hold the nuts with a small driver while tightening; recesses are not hex locks.
4. Slide the probe through P1 and couple L1's fork to the barrel lug with the retained M2 cross-bolt. This is a **tool-operated service disconnect**: remove power and support the probe before removing it. It is not a rapid emergency release.
5. Attach L3 below the plate using its four M3 slots; select bolt length for the actual plate. Align the motor without bending the screw. Retain P10/P11 switch brackets and set the two NC limit switches by continuity, before mechanical stops.
6. Install the revised D5/D6 servo cradle and clamp. Use three M2×25 socket-head screws from the recessed front seats, with washers and nuts behind D6. Assemble before installing D1. The clamp holes are at local Y/Z (6.8,-6), (35.2,-6), (35.2,-17.8) mm. Drill the two revised M3 top-plate holes at local X/Y (-31,0) and (-8,0) mm using the STEP as the datum; do not reuse the old Y=36 holes. Retain the door journal, retainer, horn and open-position Hall sensor. Dry-cycle the entire mechanism unpowered before connecting a driver.
7. Route the plug cable through the original bore with a free service loop for 63.9 mm motion. Route it away from screw/door and check its bend radius through the whole cycle. This cable routing is not validated by the CAD envelope tests.

Motor/nut prints: PETG or another suitably tough material; 0.2 mm layers, at least five perimeters and generous local solid material around bolts. Print orientation is supplied as a starting point, not a strength certificate. Inspect bridging/support removal and keep print debris off the screw. No particular filament/printer tolerance has been physically qualified.

## Intended control sequence — not installed firmware

Closed + retracted → open door → verify door-open Hall → extend with both end switches monitored → stop at extension limit → retract → verify retract limit → close door.

A limit trip, missing Hall transition, contradictory switch states, stall/timeout or communications loss must stop the drive and retain a fault. Do not close the door onto a partially extended probe. Home gently against the retract switch; step count alone does not establish position. Use a current-limited STEP/DIR driver, not the former DC-motor wiring. See the BOM voltage/current limits.

The screw can develop substantial force. Its advertised thrust is not a safe docking-force setting, and current is not a direct force measurement. Bench-test a slow approach, connector insertion force, missed-step behavior, stops and fault response before powered docking. No self-locking or unpowered holding claim is made.

## Evidence boundary

This is an exported, geometry-checked **mechanical prototype**, not installed or physically tested hardware. Nominal motor/nut dimensions have a manufacturer source; thread pitch is represented analytically, not as a detailed thread mesh. Actual motor end play, printed fits, shaft straightness, thermal behavior, cable routing, mount strength, contact force, electrical charging and docking remain unverified. No robot service, serial owner, firmware, power threshold or live movement was changed.
