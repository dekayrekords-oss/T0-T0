# T0-T0 • Mobile companion robot

A six-axis phone neck on a mobile base, with voice, facial expressions, a watchdog and a retractable dock. The images below are CAD renders. Click either one to rotate the model on GitHub.

| [Full robot in 3D](previews/T0-T0.stl) | [V14 neck in 3D](previews/V14-neck.stl) |
| :---: | :---: |
| [![Mobile robot with raised phone mount](previews/robot.png)](previews/T0-T0.stl) | [![Curved arm and disc attachment](previews/neck.png)](previews/V14-neck.stl) |

**[Build guide](BUILD.md) · [Parts lists](BOM.md) · [Print queue](PRINT_INDEX.csv) · [Download the interactive viewer](https://raw.githubusercontent.com/dekayrekords-oss/T0-T0/main/previews/T0-T0.html)**

Save the HTML file and open it locally. Use **High** or **Park**, drag to orbit and switch off **Show robot body** to inspect the joints. The viewer runs offline. The reduced STL previews are for inspection only.

## Choose a build

| [V14 yaw drive](cad/curved_phone_neck/v14_imperial_streamlined/print/) | [V15 lead-screw dock](cad/r2_scomp_dock_v15_leadscrew/README.md) |
| --- | --- |
| ![20-tooth pinion and separate driven gear](previews/drive.png) | ![Beltless charging probe and hatch in section](previews/dock.png) |
| [13 prints](cad/curved_phone_neck/v14_imperial_streamlined/print/) · [Neck BOM](V14_BOM.csv) · [Gear check](YAW_CHECK.csv) | [STEP files](cad/r2_scomp_dock_v15_leadscrew/generated/step/) · [Wall and socket](cad/r2_scomp_dock_v15_leadscrew/retained/) · [Hardware](cad/r2_scomp_dock_v15_leadscrew/BOM/) |

Start with the **unpowered bench fit**. Use the [module list](MODULES.csv) for the donor base, electronics tray, Orin enclosure and camera insert. The [CAD inventory](MODEL_INDEX.csv) includes earlier generator inputs and assembly references. Use only the print queue for slicing.

## Explore the software

| Component | Entry points |
| --- | --- |
| Robot control | [Neck controller](v14_imperial_neck_controller.py), [navigation](toto_autonomous_navigator.py), [mapping](toto_house_mapper.py) |
| Voice and expression | [Attention listener](audio/toto_attention_listener.py), [reaction library](reactions/), [display](display/) |
| Interfaces | [Dashboard](dashboard/server.py), [Android companion](android-companion/), [Android command center](android-command-center/) |
| Watchdog | [PlatformIO firmware](watchdog/firmware/platformio.ini), [Jetson integration](watchdog/jetson/) |

### Offline checks

From the repository root in a Python environment with Pillow installed, run

```sh
python3 -m unittest test_v14_imperial_neck_controller reactions.test_catalog
```

These 15 tests passed with simulated outputs. All 13 V14 print meshes were watertight and matched the manifest dimensions and triangle counts. Hardware fit, electrical integration and powered operation remain unverified.

This export omits household maps, personal recordings, device pairings, credentials and separately provisioned model weights. Network examples use placeholders. Supply local configuration privately. See [T0-T0-2](https://github.com/dekayrekords-oss/T0-T0-2) for the separate folding-arm design.
