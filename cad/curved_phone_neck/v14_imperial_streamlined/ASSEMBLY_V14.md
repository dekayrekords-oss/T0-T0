> **Earlier 10-part design** — The exported 13-part set has different yaw and head bearings. Use the root V14_BOM.csv and source/parts_v14.json for the included meshes. Do not combine the parts lists.

# Toto V14 Imperial Streamlined — Mechanical Assembly Guide

## Bill of Materials (Non-Printed Hardware)
- **Actuators**: 6× Waveshare / Feetech `ST3215` Serial Bus Servos (`ID 1` through `ID 6`)
- **Bearings**:
  - `2× 6804-2RS` (`20×32×7 mm`) — Base Yaw Hub (`V14_yaw_shoulder_turret`)
  - `3× 696-2RS` (`6×15×5 mm`) — Shoulder, Elbow, and Wrist-Tilt off-side pivot journals (`V14_shoulder_link`, `V14_second_arm`, `V14_head_fork`)
  - `1× 6704-2RS` (`20×27×4 mm`) — Head-Turn neck ring (`V14_head_fork` / `V14_head_roll_pod`)
- **Fasteners Reduced**: **29 fewer M3 screws & nuts** than V11 (no yaw gear ring bolts, no carrier-to-shoulder-mount bolts, no head strap ear bolts, no roll strap bolts, no roll dovetail lock bolt).

---

## Step-by-Step Assembly

### 1. Base & Monolithic Yaw-Shoulder Turret (`ID 1` & `ID 2`)
1. Press the two `6804-2RS` bearings into the upper and lower bearing pockets of **`V14_yaw_shoulder_turret`**.
2. Slide **`V14_yaw_hub_beam`** into the center of **`V14_yaw_shoulder_turret`** — its integrated top and bottom axle spacer bosses automatically center the bearings against the **`V14_base_frame`** side walls (no loose axle spacers needed).
3. Secure the hub beam between the left and right walls of **`V14_base_frame`** using M4 through-bolts.
4. Mount Servo `ID 1` (Base Yaw) into the rear pocket of **`V14_base_frame`** and bolt **`V14_yaw_pinion_20T`** onto its output horn, meshing with the integrated `40T` helical gear ring on **`V14_yaw_shoulder_turret`**.
5. Slide Servo `ID 2` (Shoulder Pitch) into the top cradle of **`V14_yaw_shoulder_turret`**.
6. Clamp the assembly to the clear acrylic top plate using **`V14_platform_backer`**.

### 2. Curved Shoulder & Elbow Links (`ID 3` & `ID 4`)
1. Press a `696-2RS` bearing into the off-side pivot boss of **`V14_shoulder_link`** and attach the link to Servo `ID 2`.
2. Seat Servo `ID 3` (Elbow Pitch) into the distal pocket of **`V14_shoulder_link`**.
3. Press a `696-2RS` bearing into the proximal off-side boss of **`V14_second_arm`** and bolt the horn side to Servo `ID 3`.
4. Seat Servo `ID 4` (Wrist Tilt) into the distal pocket of **`V14_second_arm`**. Route the 3-pin ST3215 bus cable through the **two integrated underside snap cable clips** on **`V14_second_arm`**.

### 3. Streamlined Head Fork, Roll Pod & Direct-Drive MagSafe Disc (`ID 5` & `ID 6`)
1. Slide Servo `ID 5` (Head Turn) **upward from the bottom entry slot** of **`V14_head_fork`** until its output horn aligns with the `6704-2RS` bearing ring, then secure it with 2× flush M3 side screws through the `±21.5 mm` K-2SO louver walls (no external rear strap required!).
2. Attach **`V14_head_fork`** to Servo `ID 4` on **`V14_second_arm`** (horn on one side, `696-2RS` journal on the other).
3. Press the `6704-2RS` bearing onto the neck journal of **`V14_head_roll_pod`**, seat it into **`V14_head_fork`**, and drive the `4× M3` horn screws up through the long driver access tunnels in **`V14_head_roll_pod`** into the Servo `ID 5` horn (the horn spacer disc is already fused into the pod).
4. Slide Servo `ID 6` (Phone Roll) into **`V14_head_roll_pod`** from the rear and fasten with 2× M3 screws through the integrated rear retention tabs.
5. Before pressing the Apple MagSafe puck into **`V14_imperial_magsafe_disc`**, bolt the disc **directly** onto the Servo `ID 6` output horn using `4× M3x8` screws inside the recessed MagSafe cup floor.
6. Press the MagSafe charger puck into the cup, routing the USB-C cord through the bottom keyway notch.

---

## Calibrated Joint Poses (`[yaw, shoulder, elbow, tilt, head_yaw, roll]`)
- **Home Pose**: `[0°, 0°, 0°, 0°, 0°, 0°]`
- **V14 Park Pose (Tucked Under Platform)**: `[0°, 0°, +25°, +5°, 0°, 90°]` (`18.1 mm` clearance below the top deck!)
