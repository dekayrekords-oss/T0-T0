# T0-T0 parts and revision guide

Use each list with the matching assembly. These are development revisions. They have not been checked together on a physical robot.

## V14 phone neck

The [38-row BOM](V14_BOM.csv) groups prints, hardware kits and actuators by assembly. The [generator manifest](cad/curved_phone_neck/v14_imperial_streamlined/source/parts_v14.json) lists dimensions, triangle counts and individual print estimates. A hardware kit quantity applies to every component in the kit.

| Component | Quantity | Where used |
| --- | ---: | --- |
| Printed components | 13 | One of each [print STL](cad/curved_phone_neck/v14_imperial_streamlined/print/) |
| ST3215 serial bus servos | 6 | Six axes, confirm horn and mount fit |
| 608-2RS, 8 × 22 × 7 mm | 2 | Yaw |
| 696-2RS, 6 × 15 × 5 mm | 3 | Shoulder, elbow and wrist tilt |
| 6805-2RS, 25 × 37 × 7 mm | 2 | Head turn |

**Revision conflict.** The earlier ten-part assembly notes specify 6804 and 6704 bearings. The exported thirteen-part generator uses separate yaw gear, carrier and shoulder mount components and specifies 608 and 6805 bearings. Use the generator manifest with this print set. Measure the seats and check the chosen hardware before ordering. The 13 local-frame STLs are positioning copies, so printing those too would duplicate parts.

## Dock and chassis

- **V15 lead-screw dock** — [parts and vendor references](cad/r2_scomp_dock_v15_leadscrew/BOM/PARTS.csv), [fasteners](cad/r2_scomp_dock_v15_leadscrew/BOM/FASTENERS.csv), [ordering notes](cad/r2_scomp_dock_v15_leadscrew/BOM/ORDER_PARTS.md) and [assembly overview](cad/r2_scomp_dock_v15_leadscrew/README.md).
- **Enclosures** — [V6 rear sensor insert fit checks](cad/rear_sensor_insert_v6_short_ribbon/PRINT_AND_FIT.md), [V11 Orin enclosure notes](cad/imperial_orin_nano_super/wedge_undermount_v11/PRINT_NOTES.txt) and [V5 electronics tray](cad/internal_trays/electronics_v5/READ_ME_FIRST.txt).
- **Electronics** — [bench schematic](wiring/toto-orin-bench-schematic.svg) and [ESP32-S3 watchdog](watchdog/firmware/README.md). The power sketches cover earlier configurations. A complete electrical purchasing list and loaded power budget for this revision remain open.
