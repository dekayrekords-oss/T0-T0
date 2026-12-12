# T0-T0

A mobile companion robot with a six-axis phone neck, an expressive face and a charging dock. This repository brings the robot software, watchdog firmware and mechanical designs together for development.

## Explore the hardware

1. [Open the V14 model](cad/curved_phone_neck/v14_imperial_streamlined/viewer/viewer14.glb) in a glTF viewer or serve the [interactive viewer directory](cad/curved_phone_neck/v14_imperial_streamlined/viewer/) over local HTTP. The web viewer loads Three.js from a CDN.
2. Read the [parts and revision guide](BOM.md) before using the [V14 BOM](V14_BOM.csv). **Use the 13-part export.** Earlier ten-part notes specify different bearings.
3. Browse [V14 print files](cad/curved_phone_neck/v14_imperial_streamlined/print/), the [V15 dock STEP files](cad/r2_scomp_dock_v15_leadscrew/generated/step/), [dock STLs](cad/r2_scomp_dock_v15_leadscrew/generated/print_stl/) and [V6 shell](cad/shell_revision_v6/generated/). The [model index](MODEL_INDEX.csv) lists paths, sizes and SHA-256 checksums for all 174 model files, including positioning copies and fit gauges.

For CAD changes, start with the [V14 generator](cad/curved_phone_neck/v14_imperial_streamlined/source/build_v14.py) and [geometry checks](cad/curved_phone_neck/v14_imperial_streamlined/source/check_v14.py). Use an isolated Python environment with the [CAD dependencies](cad/curved_phone_neck/requirements.txt) plus `manifold3d`. Regenerate in a disposable checkout because scripts can replace outputs.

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
