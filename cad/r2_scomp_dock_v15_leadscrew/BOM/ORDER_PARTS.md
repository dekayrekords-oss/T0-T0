# V15 beltless probe drive — research order list

Procurement/design evidence only. No purchase, wiring, firmware, or installed-hardware acceptance is claimed. Prototype print geometry and fasteners are supplied; actual hardware fit remains to be checked.

## Drive

- **Integrated motor/lead screw (1):** [StepperOnline 8E11S0244AC3-150RS](https://www.omc-stepperonline.com/nema-8-external-30mm-stack-0-24a-lead-2mm-0-07874-length-150mm-8e11s0244ac-150rs). NEMA 8, 20×20 mm face, 30 mm body, 43 g, external 3.5 mm × 150 mm trapezoidal screw, 2 mm travel/rev, 1.8°, 0.24 A/phase, 25 N minimum thrust at 300 pps. POM nut included. Manufacturer [dimension SVG](https://www.omc-stepperonline.com/image/catalog/dimensions/8E11S0244AC3-150RS_Dimension.svg) specifies round flange Ø19.05 mm, flange thickness 2.54 mm, total nut length 15.88 mm, stem Ø6.35 mm, and three Ø3.17 mm holes on Ø12.7 mm PCD. Geometry is manufacturer evidence; physical fit remains untested.
- **Stepper driver (1):** [Pololu #2134 DRV8834](https://www.pololu.com/product/2134). 2.5–10.8 V motor supply, 2.5–5.5 V logic, adjustable current limit, STEP/DIR, microstepping to 1/32. Set current limit no higher than the motor's 0.24 A/phase rating; exact startup/current/step-rate behavior requires bench validation. Do not infer speed or torque from the driver's 1.5 A capability.
- **Motor supply:** TBD, current-limited supply compatible with DRV8834 2.5–10.8 V range. Do not connect the 21.6/25.2 V pack directly.

## Retained V14 support/feedback references

- **Hatch servo (1):** [FEETECH FS90](https://core-electronics.com.au/feetech-fs90-1-5kgcm-micro-servo-9g.html), model/torque and horn fit still require verification.
- **Probe limits (2):** [Omron D2F-01FL3-D / DigiKey SW1434-ND](https://www.digikey.com/en/products/detail/omron-electronics-inc-emc-div/D2F-01FL3-D/368439), retained reference; NC wiring.
- **Hatch Hall (1):** [Adafruit US5881LUA #158](https://www.adafruit.com/product/158), retained reference.
- **Hatch magnet (1):** [Radial Magnets SKU 8015](https://radialmagnet.com/our-magnets/disk-n35-d3mm-x-1mma/), retained 3×1 mm N35 disc reference.

## Printed mechanism and hardware

- L1/L2 floating nut carriage and cap; L3/L4 motor cradle and rear retainer. See `../generated/print_stl/`. Nominal nut float: 0.5 mm radial, 0.3 mm total axial.
- Retained D-profile probe guide and limit brackets; revised D5/D6 servo bracket clearance. Fastener quantities: `FASTENERS.csv`. Power supply, cable routing and installed acceptance remain open.
- No separate shaft coupler, lead-screw bearing journal, or custom thrust bearing is required by this integrated actuator concept; any external guide/support remains a design acceptance item.

## Evidence boundary

The integrated actuator's 25 N listing is vendor evidence at 300 pps, not installed thrust or stall margin. The 63.9 mm requested travel equals 31.95 screw revolutions at 2 mm/rev. Validate current limit, missed-step margin, screw straightness, nut wear/backlash, guide friction, and physical travel on the actual assembly.
