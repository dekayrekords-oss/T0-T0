CURVED LOWER-PLATFORM ELECTRONICS TRAY v5
F3 + HW-903B + HW-319-V6.0.1

This tray supersedes the v4 tray, adding the center-pole clearance. Units: millimeters.
Fit prototype: the shell dimensions come from our saved CAD, while post
positions, platform thickness and board envelopes remain estimates.
Print 10_PRINT_FIRST_shell_and_post_placement_outline before the full tray.
Set it on the lower platform with its curved edge toward the front screen.
Check the shell gap, both front posts and access to the platform attachment
points. Measure and adjust parameters.json if your robot differs.

CENTER POLE — PROVISIONAL SIZE
The user confirms a pole at the exact robot center through the lower tier.
Its diameter is not measured yet. This version has a 40 mm-wide open rear
notch with a round end centered on robot (0,0). It accommodates a pole/collar
up to 36 mm outside diameter with at least 2 mm nominal radial clearance.
The opening is also present in the placement outline. Check that outline
around the actual pole, any collar/nut and the other posts before a full print.
The open notch allows the tray to slide into position around the center pole;
there is no closed hole requiring the pole to be removed. The pole shown in
the placement preview is an assumed 36 mm reference, not a measured model.
Change center_pole_opening_diameter_mm and rebuild if a larger opening is
needed; new geometry must pass checks because PCB clearance changes.

CURVE AND POSTS
The outer tray edge follows a true circle centered on the robot, radius
144.65 mm. The shell inner radius is 146.65 mm: nominal wall gap 2 mm.
Tray footprint approximately 147.65 x 172 mm; floor 3.6 mm; rim 4 mm high.
Two open 20 mm-wide U-reliefs clear the estimated front tier posts at robot
coordinates (78,+76) and (78,-76). Estimated post diameter 6 mm leaves a
nominal 7 mm radial gap. The rear posts at (-78,+/-76) are outside the tray.
The tray goes on the LOWER platform, not beneath the robot or on the upper
platform. Its printed curved edge is a clearance edge; do not force it into
contact with the shell. Keep inlet vents and cables free.

LAYOUT AND ATTACHMENT
Tray local origin is 35 mm toward the front from robot center; +X is forward.
F3 local center (0,-58), HW-903B (0,+58), regulator (55,0).
The regulator is now farther forward. Its board mounting pitch is unchanged.
Four platform mounting slot centers are local X=+/-26, Y=+/-77 mm, or robot
X=9/61, Y=+/-77. These positions changed from v3 to clear the post reliefs.
They are NEW attachment positions, not matches to measured existing holes.
Place one 4 mm foot below each slot; use M3 bolts, washers and nuts to clamp
tray, feet and platform. Verify drilling clearance and bolt length on the
actual robot. M3 x 20 mm is a starting length for a 6.35 mm platform.

PRINT PARTS AND QUANTITIES
01_lower_platform_electronics_tray.stl: 1
02_HW903B_6mm_spacer.stl: 3
03_HW903B_under_tray_load_washer.stl: 3
04_platform_4mm_foot.stl: 4
05_PRINT_FIRST_F3_mount_coupon.stl: 1 test
06_PRINT_FIRST_HW903B_slot_coupon.stl: 1 test
07_HW319_8mm_spacer.stl: 4
08_HW319_under_tray_load_washer.stl: 4
09_PRINT_FIRST_HW319_mount_coupon.stl: 1 test
10_PRINT_FIRST_shell_and_post_placement_outline.stl: 1 test
Matching STEP files are included. REFERENCE assemblies and images show
placement; do not print reference board outlines. All print parts lie at Z=0.
PETG, 0.2 mm layers, 4 walls, 30-40 percent infill are starting settings.
Print tray and coupons flat. The geometry does not require printing support.

BOARDS
F3: 30.5 mm square mounting pattern, four integral 6 mm standoffs, M3 holes.
Use M3 mounting hardware; M3 x 16 mm is a starting bolt length. Check coupon.
HW-903B: use its THREE mounting holes, M2 hardware and three 6 mm spacers.
The fourth apparent corner is the VPU electrical pad: do not put a bolt there.
Use insulating PCB washers no larger than 4 mm near the shunt, and printed
load washers beneath the tray. Photo-derived dimensions need a coupon check.
Regulator: independent exact-revision enclosure drawing gives internal board
support pitch 50.8 x 29.28 mm. Four adjustable windows accept M3 center pitch
48.0-53.6 x 20.48-38.08 mm. This is not a factory PCB drawing.
Use four 8 mm spacers, four 9 mm load washers below the tray and insulating
washers on the PCB. M3 x 20 mm is a starting bolt length. Check coupon against
actual holes. Do not force PCB or let hardware touch copper/components.
The regulator outline 66 x 40 mm and component envelope 78 x 60 x 22 mm
remain conservative estimates. Leave terminal, trimmer, display and cable
access; strain-relieve cables. The mount does not establish current capacity.

VALIDATION
See validation.json for measured mesh bounds, watertightness, winding, single
connected solids, flat printing placement, bolt adjustment and spacer support,
clearance from all four estimated posts, lower-platform boundary, and collision
checks against the existing robot and all four actual shell quarter STEP files,
including inward shell bosses and seam tabs. Component envelopes are checked
against the shell; their locations/sizes are approximate. The center-pole keepout is checked against the tray, feet, boards, connector
envelopes and placement outline; a sampled insertion sweep past the center
pole is also checked. Assembly requires access through the removable shell;
the sweep checks the center pole only, not a closed-shell installation path.
Physical fit has not been tested. Estimated upper-platform clearance above
the regulator: 38.6 mm.

SOURCES
Shell: cad/parameters.json and cad/output/shell_*_DRAFT.step.
Posts/platform: cad/robot_reference/parameters.json and saved robot STEP.
HW-903B: user photos 1076-1078.
HW-319-V6.0.1: supplied photo plus OX drawing, dated 2024-07-16:
https://blog.ooxx.dk/wp-content/uploads/2024/07/Case-for-HW-319-V6.0.1.pdf
F3: https://shop.seriouslypro.com/sp-racing-f3-osd-pdb
LM2596 chip specifications: https://www.ti.com/product/LM2596
Build source is included for reference; running it requires CadQuery/trimesh
and the original CAD project directory containing shell/robot references.
