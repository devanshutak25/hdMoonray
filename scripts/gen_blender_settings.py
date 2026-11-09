"""Generate dcc/blender/moonray_hydra/scene_variables.json: the MoonRay SceneVariables the Blender extension shows.

Types, defaults, enums, labels and tooltips come from MoonRay's own class metadata (rdl2_json_exporter), so the
Render tab follows MoonRay. Rerun after MoonRay's SceneVariables change, from a shell with the runtime env:
  . scripts\\moonray_env.ps1; python scripts\\gen_blender_settings.py
"""
import json
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "dcc/blender/moonray_hydra/scene_variables.json"

# Panels in Render tab order: (title, attributes listed first, MoonRay group to take the rest from).
# Sampling adds the adaptive/light-sampling attributes MoonRay leaves ungrouped; Light Paths splits the path
# depths out of MoonRay's long Sampling group, as Cycles does.
GROUPS = [
    ("Sampling", ["sampling_mode", "min_adaptive_samples", "max_adaptive_samples", "target_adaptive_error",
                  "light_sampling_mode", "light_sampling_quality"]),
    ("Light Paths", ["max_depth", "max_diffuse_depth", "max_glossy_depth", "max_mirror_depth", "max_presence_depth",
                     "max_hair_depth", "max_subsurface_per_path", "russian_roulette_threshold",
                     "transparency_threshold", "presence_threshold"]),
    ("Volumes", []),
    ("Fireflies Removal", []),
    ("Filtering", []),
    ("Global Toggles", []),
    ("Caching", []),
    ("Motion and Scale", []),
]
# Set by the extension from Blender's own settings (film transparency, unit scale), or ignored by hdMoonray.
SKIP = {"lights_visible_in_camera", "enable_motion_blur", "motion_steps", "scene_scale"}
TYPES = {"Int", "Float", "Bool"}


def main():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "builtin.json"
        subprocess.run(["rdl2_json_exporter.exe", "--builtin", "--out", str(path)], check=True)
        sv = json.loads(path.read_text())["scene_classes"]["SceneVariables"]
    attrs, groups = sv["attributes"], sv["grouping"]["groups"]

    owner = {n: title for title, extra in GROUPS for n in extra}  # explicit lists win over MoonRay's grouping
    out = []
    for group, extra in GROUPS:
        names = extra + sorted(groups.get(group, []), key=lambda n: attrs[n]["order"])
        entries = []
        for n in names:
            a = attrs[n]
            if n in SKIP or owner.get(n, group) != group or a["attrType"] not in TYPES:
                continue
            e = {"name": n, "type": a["attrType"], "default": a["default"],
                 "label": a["metadata"].get("label", n.replace("_", " ")), "comment": a["metadata"].get("comment", "")}
            if "enum" in a:
                e["enum"] = sorted(a["enum"].items(), key=lambda kv: kv[1])
            entries.append(e)
        out.append({"group": group, "attrs": entries})
    OUT.write_text(json.dumps(out, indent=1) + "\n")
    print(f"{OUT}: {sum(len(g['attrs']) for g in out)} settings in {len(out)} groups")


if __name__ == "__main__":
    main()
