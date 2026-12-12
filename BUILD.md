# T0-T0 • Mechanical build guide

[Parts and revision map](BOM.md) · [Print queue](PRINT_INDEX.csv) · [Neck hardware](V14_BOM.csv) · [Remaining hardware](MODULES.csv) · [Interactive assembly](previews/T0-T0.html)

**Start with a supported, unpowered fit trial.** The 13-part V14 neck is a separate build from the V15 dock. A rolling base, stacked platforms and their existing supports are donor hardware. The white shell, camera insert, electronics tray, Orin case and dock each have their own mating surfaces. Check each separately before combining them.

## 1. Plan the work

- Gather calipers, a square, hex drivers, soft supports, small clamps, a deburring tool and a slicer with a millimetre profile. Use inert substitutes for the phone, camera and boards during first fit. Keep the batteries, power and signal cables disconnected.
- Take dimensions from the component drawings and your actual hardware. The [print index](PRINT_INDEX.csv) gives each file's bounding box and quantity. Import at 1:1 in mm, check the bed orientation and inspect the sliced layers. Do not scale mating parts to fit a small printer.
- The neck set totals **13 pieces and 858.5 g estimated PETG** before waste. The manifest is an estimate. Use your slicer's material total. Check one bearing seat, a pivot, horn recess and nut pocket with samples before committing to the set. Verify that the two gear faces sit at the same height.
- Only slice files selected in the print queue. Local-frame meshes, previews, STEP assemblies, component envelopes and earlier generator inputs are references. The two V6 front variants are alternatives. Test gauges do not stay in the assembly.

## 2. Assemble the neck on a supported fixture

![V14 yaw drive, side plate and gear pair](previews/drive.png)

Use the [part-by-part hardware table](V14_BOM.csv) from top to bottom. Each hardware row belongs to the named print. A kit quantity applies to every element of that kit. Keep all joints supported. Leave screw lengths provisional until you have measured the assembled grip, horn thread depth and exit clearance.

1. **Platform sandwich.** Offer the base frame to the donor platform with the backer on the opposite face. Check access to all four M4 fasteners, the shoulder sweep and the cable path. Check the existing holes before making permanent changes. The donor platform and post locations are estimates.
2. **Yaw bearing stack.** Seat both 608 bearings in the carrier. Align the hub beam and the 8 mm OD axle tube with the bearing bores. Fit the M5 axial hardware and check free movement without crushing the stack. Offer the beam to the frame. Keep the moving carrier separate from the fixed frame.
3. **Yaw drive.** Fit the J1 servo to the side mount and the 20-tooth pinion to its horn. Put the 40-tooth gear on the carrier. Capture the carrier nuts before access closes. Dry-stack the shoulder mount above the gear. Check the two M3 bolt groups against the holes, seating faces and thread depth. Verify mesh and end play by hand with the drive decoupled. Stop on contact or binding.
4. **Shoulder and elbow.** Test the J2 and J3 STS3250 housings, mounting ears and horns against the saddles. Assemble the curved shoulder link and second arm with opposing bearing cheeks. Fit a 696 bearing and a 6 × 12 mm stub at each supported pivot. The horn and opposite support should share an axis. Check fastener access before closing the second arm.
5. **Wrist and head.** At J4, use the third 696 bearing and stub in the fork. Trial-fit its horn and J5 through the fork opening. Seat the two 6805 bearings. Secure the head hub to the J5 horn while the screw heads are accessible. Capture the four hub nuts, then offer the roll housing to the hub.
6. **Phone disc.** Fit J6 to the roll housing and the magnetic disc to its horn. Check the three rim retainers, cable exit and disc clearance with an inert puck. Retain the test load independently. Leave a service loop at every joint. Do not use a real phone for initial fit.
7. **Inspection.** Check for rocking, trapped wires, exposed screw tips, bearing drag and panel contact. Record the actual horn alignment, spacers and dimensions for your revision. The viewer's pose presets are illustrative. Do not send them to hardware.

### What the geometry checks show

[The original check](cad/curved_phone_neck/v14_imperial_streamlined/source/check_v14.py) recorded gear intersections in 8 of 22 named configurations and zero wrist-sweep hits. It assigns the pinion to the fixed frame. The [separate gear test](cad/curved_phone_neck/v14_imperial_streamlined/source/check_yaw_pair.py) rotates the 20T pinion about its own axis at twice the opposite angle of the 40T wheel. The [31 sampled results](YAW_CHECK.csv) show zero computed intersection at each whole degree from −15° to +15° for that pair. Neither test establishes backlash, strength, continuous clearance or actual motion. Historical mass and ten-part comparison figures in the original checker do not describe this print queue.

## 3. Fit the other modules

| Module | Fit sequence and decision |
| --- | --- |
| [V6 shell](cad/shell_revision_v6/generated/) | Offer the left, rear and service sections to the donor. Choose the draft or outward-headlight front. Leave removable access for the tray and harness. The headlight-only mesh is a change reference. |
| [V5 lower tray](cad/internal_trays/electronics_v5/READ_ME_FIRST.txt) | Print 10 first, then coupons 05, 06 and 09. Check the actual pole, posts and shell. Place the feet under the tray on the lower platform with the arc facing forward. Use three mounts on HW-903B. The fourth corner is an electrical pad. |
| [V11 Orin wedge](cad/imperial_orin_nano_super/wedge_undermount_v11/PRINT_NOTES.txt) | Check panel 03, coupon 05 and one cap 04 first. Verify the existing wedge pattern and connector access. Fit the main box, insulating washers and board, then panel and shroud. Check fan and cable clearance. |
| [V6 sensor insert](cad/rear_sensor_insert_v6_short_ribbon/PRINT_AND_FIT.md) | Fit cradle 05 and clamp 04 first. Follow the linked pad and ribbon sequence. Check the retainer, removable shelf and tie slots against the actual arm window. |
| [V15 dock and retained wall](cad/r2_scomp_dock_v15_leadscrew/README.md) | Start with the fit gauges. Build the wall and socket separately. Check alignment, guide travel and hatch sweep with the probe disconnected. The V14 dock belt and idler are obsolete. |

## 4. Reproduce the neck files

In a **disposable clone**, use Python 3.11 and run the following from the repository root. The generator writes over its local output directories. The viewer reads its companion assets from the checkout.

```sh
python3.11 -m venv .venv
. .venv/bin/activate
python -m pip install -r cad/curved_phone_neck/requirements.txt
neck=cad/curved_phone_neck/v14_imperial_streamlined
python "$neck/source/build_v14.py"
python "$neck/source/check_v14.py"
python "$neck/source/check_yaw_pair.py"
python "$neck/viewer/make_viewer_v14.py"
npm install --no-save --ignore-scripts three@0.147.0
python "$neck/viewer/offline.py" node_modules/three
```

Open [the bundled viewer](previews/T0-T0.html) locally. The generator reproduced all 13 print files byte-for-byte in the publication check. The CAD inputs from V10, V11 and V13 are included only for this generator.

## Before considering power

The kit ends at mechanical fit and offline software checks. Still required are measured mounting hardware, harness lengths, electrical protection, power distribution under load, verified joint limits and physical tests of stability, interference and retention. The earlier [bench schematic](wiring/toto-orin-bench-schematic.svg) is a planning reference. Do not use it as a six-axis wiring or charging specification.
