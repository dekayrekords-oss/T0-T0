> **Earlier 10-part design** — The exported 13-part set has different yaw and head bearings. Use the root V14_BOM.csv and source/parts_v14.json for the included meshes. Do not combine the parts lists.

# Toto V14 Imperial Streamlined — 6-Axis Curved Phone Neck (`v14_imperial_streamlined`)

## Overview
**Toto V14 Imperial Streamlined** is a complete mechanical and stylistic evolution of the Toto 6-axis curved phone neck. Inspired by **Star Wars Imperial / K-2SO security droid architecture**, V14 fuses multi-piece bolted stacks into monolithic structural components, eliminates protruding side clamp straps and dovetail adapter blocks, and carves recessed armor panel lines, louver vents, octagonal bevels, and underside snap cable clips directly into the CAD geometry.

---

## Key Upgrades vs. V11 & V13

| Metric | V11 Curved Phone Neck | V13 Park-Pose Fix | **V14 Imperial Streamlined** | Improvement |
| :--- | :---: | :---: | :---: | :--- |
| **Total Printed Parts** | 24 | 19 | **10** | **-58% vs V11 / -47% vs V13** |
| **Printed Fasteners Eliminated** | Baseline | -10 screws | **-29 screws & nuts** | Zero intermediate joint stacks |
| **Head Width (`X` Envelope)** | `61.0 mm` | `61.0 mm` | **`52.0 mm`** | **`-9.0 mm` narrower head fork** |
| **MagSafe Axial Overhang** | `42.0 mm` | `42.0 mm` | **`34.5 mm`** | **`-7.5 mm` closer to head-turn axis** |
| **Estimated Printed Mass (PETG)** | `~890 g` | `~874 g` | **`842 g`** | Lighter & stiffer monolithic joints |
| **Support-Free Print Bed (`z=0`)** | Yes | Yes | **10 / 10 (`100%`)** | Every part prints flat without supports |
| **Manifold / Collision Checks** | Pass | Pass | **`0` Collisions (`18.1 mm` park clearance)** | Verified across 9 poses × 2 rolls + `-165°..+5°` tilt |

---

## Five Major Structural Consolidations & Aesthetic Upgrades

1. **Monolithic Yaw-Shoulder Turret (`V14_yaw_shoulder_turret`)**
   - Fuses **3 separate V11 parts** (`V11_yaw_carrier` + `V11_yaw_gear_40T` + `V11_shoulder_mount`) into a single rigid Imperial turret drum.
   - Eliminates **16 M3 fasteners and heat-set inserts** at the highest-moment joint on the arm, completely removing joint lash between the yaw drive and shoulder pitch axis.
   - Features K-2SO cheek armor frames, 4-slot cooling louvers, and a `±15°` swing-clearance waist bevel inside the base frame.

2. **Self-Spacing Yaw Hub Beam (`V14_yaw_hub_beam`)**
   - Fuses `V11_yaw_hub_beam` and both `V11_yaw_axle_spacer` rings into a single self-centering axle beam with an engraved Imperial dorsal spine.

3. **Strapless Monolithic Head Fork (`V14_head_fork`)**
   - Fuses the rear servo retention bridge directly into the head fork, eliminating `V13_head_strap` and its protruding side bolt ears.
   - Reduces head width from `61.0 mm` to **`52.0 mm` (`-9.0 mm`)** while retaining full `0.00 mm³` clearance around the `ID 5` ST3215 servo and `V14_second_arm` throughout the `-165°` to `+5°` wrist tilt sweep.
   - The `ID 5` head-turn servo slides upward from the bottom entry slot and locks via 2 flush side M3 flange screws.

4. **Monolithic Imperial K-2SO Head Roll Pod (`V14_head_roll_pod`)**
   - Fuses **4 separate V11 parts** (`V11_head_hub` + `V11_head_horn_disc` + `V11_roll_housing` + `V11_roll_strap`) into one sleek, chamfered Imperial droid head pod with integrated rear servo retention tabs, side armor frames, and louver arrays.

5. **Direct-Drive 8-Vane Imperial MagSafe Disc (`V14_imperial_magsafe_disc`)**
   - Completely eliminates `V11_roll_receiver` (`29 g` dovetail block + lock bolt).
   - Bolts directly to the `ID 6` phone-roll ST3215 servo horn using 4 counterbored `M3x8` screws inside the MagSafe cup floor before seating the Apple MagSafe puck.
   - Pulls the iPhone 17 **7.5 mm closer** to the head-turn axis (reducing wrist/neck cantilever torque by `~18%`) and features an 8-vane Imperial emitter bevel on the rear face.

6. **Integrated Underside Snap Cable Clips (`V14_second_arm`)**
   - Replaces external zip-ties with **2 integrated C-shaped snap cable clips** along the underside of the second arm for clean, snag-free `3-pin TTS` servo bus routing, plus a recessed Imperial I-beam web pocket and distal K-2SO louver array.

---

## Directory Structure
- `print/` — **10 ready-to-slice STL files** oriented flat on the print bed (`z_min = 0.0`, `0` supports required).
- `local_frames/` — **10 kinematic-frame STL files** for forward-kinematics simulation and collision checking.
- `viewer/` — Interactive 3D WebGL kinematic viewer (`index.html`, `viewer14.glb`, `viewer_glb.txt`). Open `viewer/index.html` directly in any browser!
- `renders/` — Multi-angle 3D engineering renders (`V14_imperial_assembly.png`, `V14_parts_gallery.png`, `V14_head_streamlined_closeup.png`, `V14_monolithic_turret_closeup.png`).
- `source/` — Parametric Manifold3D build script (`build_v14.py`), kinematic collision verifier (`check_v14.py`), and render generator (`render_v14.py`).
- `PRINT_LIST_V14.txt` — Slicer settings, per-part dimensions, print orientations, and filament weights.
- `ASSEMBLY_V14.md` — Step-by-step mechanical assembly and servo wiring guide.
