# T0-T0 • Parts and revision map

For one neck build use [V14_BOM.csv](V14_BOM.csv) and the donor and neck rows in [MODULES.csv](MODULES.csv). For the other modules select only their rows and the matching [print queue](PRINT_INDEX.csv). Quantities in the queue include test gauges. Never add the positioning copies or reference meshes from the [full model inventory](MODEL_INDEX.csv).

| V14 neck | Quantity | Source |
| --- | ---: | --- |
| Printable parts | 13 | [Print folder](cad/curved_phone_neck/v14_imperial_streamlined/print/), [generator manifest](cad/curved_phone_neck/v14_imperial_streamlined/source/parts_v14.json) |
| ST3215 | 4 | J1 yaw, J4 tilt, J5 head turn, J6 roll |
| STS3250 | 2 | J2 shoulder, J3 elbow |
| 608-2RS, 8 × 22 × 7 mm | 2 | Yaw carrier |
| 696-2RS, 6 × 15 × 5 mm | 3 | Shoulder, elbow, wrist tilt |
| 6805-2RS, 25 × 37 × 7 mm | 2 | Head turn |

**Revision decision.** Both [controller definitions](v14_imperial_neck_controller.py) and the [CAD controller](cad/curved_phone_neck/v14_imperial_streamlined/source/v14_imperial_neck_controller.py) specify a mixed six-servo set. The earlier ten-part assembly notes describe six identical servos and different bearings. Keep those notes with the earlier design. Measure the actual servo ears, horns, bearing fits and donor platform before committing to hardware.

## Dock and wall

Use these together for one beltless V15 fit trial. Each sheet describes a different part of the same assembly.

- [Parts](cad/r2_scomp_dock_v15_leadscrew/BOM/PARTS.csv) and [selection notes](cad/r2_scomp_dock_v15_leadscrew/BOM/ORDER_PARTS.md) cover the motor, driver, hatch and feedback components.
- [New hardware](cad/r2_scomp_dock_v15_leadscrew/BOM/FASTENERS.csv) covers the drive conversion. [Retained hardware](cad/r2_scomp_dock_v15_leadscrew/BOM/RETAINED.csv) expands its carry-over references, including the single carriage cross-bolt. Count that bolt once.
- [Wall joint map](cad/r2_scomp_dock_v15_leadscrew/BOM/WALL_JOINTS.csv) locates the 52 fasteners already counted in the retained sheet. Use the revised return section and the S1–S3 socket parts with the [wall set](cad/r2_scomp_dock_v15_leadscrew/retained/print_stl/).
- [Assembly and fit checks](BUILD.md) describe the remaining modules and open measurements. Supply, connector and protection choices remain open. The listed construction scope is a mechanical prototype.
