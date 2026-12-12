"""Package only the current print parts and selected references, excluding stale files."""
import json
import shutil
import zipfile
from pathlib import Path
ROOT = Path(__file__).resolve().parent
OUT = ROOT / "output"
shutil.copy2(ROOT / "READ_ME_FIRST.txt", OUT / "READ_ME_FIRST.txt")
for filename in ("regulator_research.json", "build_tray.py", "render_tray.py"):
    shutil.copy2(ROOT / filename, OUT / filename)
v = json.loads((OUT / "validation.json").read_text())
names = ["READ_ME_FIRST.txt", "parameters.json", "validation.json", "regulator_research.json", "build_tray.py", "render_tray.py",
         "tray_with_boards_REFERENCE.step", "tray_in_robot_coordinates_REFERENCE.step",
         "tray_with_boards_preview.png", "between_platforms_reference.png"]
for part in v["parts"]:
    names.extend([part["file"], str(Path(part["file"]).with_suffix(".step"))])
with zipfile.ZipFile(ROOT / "Robot_Lower_Platform_F3_HW903B_HW319_Tray_v5_CENTER_POLE.zip", "w", zipfile.ZIP_DEFLATED) as z:
    for name in names:
        z.write(OUT / name, "Robot_Electronics_Tray/" + name)
with zipfile.ZipFile(ROOT / "Robot_Lower_Platform_F3_HW903B_HW319_Tray_v5_CENTER_POLE.zip") as z:
    assert z.testzip() is None
    assert len([n for n in z.namelist() if n.endswith(".stl")]) == len(v["parts"]) == 10
print(json.dumps({"package": str(ROOT / "Robot_Lower_Platform_F3_HW903B_HW319_Tray_v5_CENTER_POLE.zip"),
                  "stl_files": len(v["parts"]), "integrity": "passed"}))
