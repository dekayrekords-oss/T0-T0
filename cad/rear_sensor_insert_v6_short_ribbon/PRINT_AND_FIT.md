# Toto V6 short-ribbon camera and sensor insert

This insert is designed for the camera and XIAO ESP32-S3 Sense connected by the short ribbon shown in the supplied photographs. The XIAO is vertical directly behind the rear-facing camera. The camera housing's front face is at the existing box rear edge; the lens projects 7.9 mm outside. Choose the camera height to suit the actual ribbon's relaxed fold.

Print one each:

| File | Purpose |
|---|---|
| `01_MAIN_sensor_carrier.stl` | Existing-arm insert, rear camera pocket, XIAO supports, and lidar supports. |
| `02_XIAO_retaining_frame.stl` | Captures the XIAO PCB edge while leaving GPIO rows accessible. |
| `03_LIDAR_tape_shelf.stl` | Removable shelf for the 40 x 20 mm lidar controller. |
| `04_CAMERA_back_clamp.stl` | Thin padded clamp behind the camera housing. |
| `05_CAMERA_sliding_cradle.stl` | Camera pocket that stays with the connected camera/board stack. |

The measured connected depth is 25 mm from the back of the XIAO to the front of the lens cap. The nominal model places the XIAO back at V=17.1 and the lens front at V=-7.9. This is a cap-to-board measurement, not a measured optical-plane datum. Camera height is adjustable from H=22 to H=31 with the main-carrier vertical slots; H=22.032 is the catalog/native starting position. The range is mechanical adjustment only and does not prove short-ribbon reach.

## Hardware

- Two M2.5 x 8 mm screws for the camera clamp and its height slots. The screws pass through the 2.4 mm main rail and 1.2 mm clamp, then engage about 4.4 mm of the cradle's 2.1 mm printed pilots.
- Four M2.5 x 6 mm screws: two for the vertical XIAO retaining frame and two for the lidar shelf. Use heads no larger than 5 mm diameter x 3 mm high for all six screws. Start threads gently with the electronics removed; snug only.
- Four small 0.5 mm soft camera pads, compressed to a nominal 0.38 mm gap, on the camera housing perimeter. Do not put pads on the lens, sensor, ribbon or ears.
- Four small 0.3 mm soft, electrically insulating PCB pads, compressed to a nominal 0.25 mm gap. Place them on the retaining frame's short-end contact surfaces, inward of the PCB's rounded corners (about 5.9 to 7.2 mm either side of the centerline).
- Two 2.5 mm zip ties for the carrier's side slots and existing arm windows.
- Electrically insulating double-sided tape for the lidar PCB; the model assumes 1 mm tape and 1.6 mm PCB thickness.

## Assembly

1. Print `05_CAMERA_sliding_cradle` and `04_CAMERA_back_clamp` first. With Toto powered off and the camera still connected to the XIAO, place the lens through the rear opening and seat the square camera housing against the cradle's front corner stops. The camera cradle and clamp have a 13.4 mm-wide ribbon exit at the **top**, toward the Sense camera connector. Keep the ribbon in this open path; do not pull, twist, or sharply fold it.
2. Assemble the connected unit in the main carrier outside the arm box. Rest the XIAO vertically against its front corner supports, with USB-C down and GPIO toward the open interior. Leave its retaining frame off. Place the padded camera clamp behind the camera housing, with the upper pads below the cable notch. Loosely install the two M2.5 x 8 mm fasteners through the **main-carrier height slots**, through the clamp clearance holes, and into the cradle pilots. While supporting the PCB, slide the camera pocket until the short ribbon rests naturally without tension or a sharp crease. Tighten the camera fasteners before fitting the XIAO retaining frame, which can obstruct screwdriver access. The clamp must press on the camera housing perimeter only.
3. Fit the four thin PCB pads and the XIAO retaining frame. Fasten its two lateral side bosses with two M2.5 x 6 mm screws. No screw passes through the XIAO PCB. Confirm that tightening the frame does not move the board, bend it, or tension the ribbon. Both GPIO rows must remain accessible from the robot's interior.
4. Fit the lidar shelf with its two M2.5 x 6 mm screws. Tape the 40 x 20 mm board to the shelf. Keep the 10 mm-high rear connector and 5 mm USB height clear, and insulate any underside parts.
5. Seat the insert in the original arm box and attach the two side ties through the existing windows. Check the ribbon bend, USB access, lidar connector, camera view, and brass crossbar by hand before powering or moving Toto.

## Print and fit notes

Use millimetres at 100%. PETG is a reasonable starting material with 0.2 mm layers, four walls and about 30% infill. The camera cradle, camera clamp, vertical PCB frame and lidar shelf are supplied flat; print the main carrier upright as supplied. Inspect bridges in the slicer and use local supports if needed. Deburr the camera pocket and slots. The optional lower fit gauge checks the bay width and sill seating, not the upper components or ribbon route.

The camera pocket is modeled from the supplied M12 OV2640 reference and the real connected-stack photographs. The exact camera revision, ribbon bend radius, pad preload, connector positions, printed thread strength, and physical arm fit are unverified. Treat the first print as a supervised fit check. Do not force the connected stack into the pocket. Fit the cradle and clamp first by hand; if temporarily testing them off the carrier, use 2.4 mm spacers rather than bottoming the M2.5 x 8 mm screws.

The CAD checks cover the unchanged V11/V14 arm frame, rear insertion, GPIO access, rigid electronics clearances, and the stated 25 mm stack placement. They do not prove cable flex, electrical compatibility, continuous arm motion, or physical acceptance.
