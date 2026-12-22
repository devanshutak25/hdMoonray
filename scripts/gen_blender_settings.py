"""Generate the Blender extension's MoonRay metadata from MoonRay's own class metadata (rdl2_json_exporter):
  dcc/blender/moonray_hydra/scene_variables.json: the SceneVariables shown in the Render tab.
  dcc/blender/moonray_hydra/shader_nodes.json: every material, map, normal map, displacement and volume shader,
  and EnvLight (as a world node), turned into shader nodes by the extension.
  dcc/blender/moonray_hydra/display_filters.json: every display filter, for the View Layer tab.

Types, defaults, enums, labels and tooltips follow MoonRay. Rerun after MoonRay's shaders or SceneVariables change,
from a shell with the runtime env:
  . scripts\\moonray_env.ps1; python scripts\\gen_blender_settings.py
"""
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "dcc/blender/moonray_hydra/scene_variables.json"
NODES_OUT = ROOT / "dcc/blender/moonray_hydra/shader_nodes.json"
FILTERS_OUT = ROOT / "dcc/blender/moonray_hydra/display_filters.json"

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
    ("Deep Images", []),
]
# Set by the extension from Blender's own settings (film transparency, unit scale), or ignored by hdMoonray.
SKIP = {"lights_visible_in_camera", "enable_motion_blur", "motion_steps", "scene_scale"}
TYPES = {"Int", "Float", "Bool"}


# Shader node kinds by MoonRay class type, and the interfaces of SceneObject attributes that become node sockets.
KINDS = {"DwaBaseLayerable": "material", "DwaBaseHairLayerable": "material", "Material": "material",
         "Map": "map", "NormalMap": "normal", "Displacement": "displacement", "Volume": "volume",
         "DisplayFilter": "filter"}
SOCKET_INTERFACES = {"DwaBaseLayerable": "material", "DwaBaseHairLayerable": "material", "DwaBase": "material",
                     "Material": "material", "Volume": "volume", "Map": "map", "NormalMap": "normal",
                     "Displacement": "displacement", "RenderOutput": "aov"}
# Vec3d goes to hdMoonray as a GfVec3f, which ValueConverter accepts for Vec3d attributes.
VALUE_TYPES = {"Bool", "Int", "Float", "Rgb", "Rgba", "Vec2f", "Vec3f", "Vec3d", "Vec4f", "String", "FloatVector",
               "IntVector", "RgbVector", "Vec2fVector", "Vec3fVector", "StringVector"}


def _enable_if(meta):
    # MoonRay writes this as a Python repr: "OrderedDict({'show_diffuse': 'true'})"
    return dict(re.findall(r"'([^']+)': '([^']*)'", meta.get("enable if", "")))


DISABLE_TERM = re.compile(r"(\w+)\s*(==|!=|<)?\s*('[^']*'|[^\s'}]+)")


def _disable_when(meta, where):
    """MoonRay's "disable when" as [[[attr, op, value], ...], ...]: the input is disabled when every term of any
    clause holds. "{ a == 0 b != 'x' } { c 1 }": clauses in braces, terms ANDed (also with &&), no operator means ==."""
    clauses = []
    for body in re.findall(r"\{([^}]*)\}", meta.get("disable when", "")):
        body = body.replace("&&", " ")
        terms = [[m[0], m[1] or "==", m[2].strip("'")] for m in DISABLE_TERM.findall(body)]
        if terms and not DISABLE_TERM.sub("", body).strip():
            clauses.append(terms)
        else:
            print(f"{where}: can't read disable when {{{body}}}")
    return clauses


def _number(s):
    return float(str(s).rstrip("fF"))


def shader_nodes(classes):
    out = []
    for name, c in sorted(classes.items()):
        kind = "world" if name == "EnvLight" else KINDS.get(c.get("type"))
        if not kind or name.startswith(("ND_", "Test")):
            continue
        groups = (c.get("grouping") or {}).get("groups", {})
        # A group can list a structure (iridescence_ramp): its members name it in their structure_name.
        members = {}
        for n, a in (c["attributes"] or {}).items():
            members.setdefault(a.get("metadata", {}).get("structure_name"), []).append(n)
        group_of = {}
        for g, names in groups.items():
            for a in names:
                for n in [a] if a in (c["attributes"] or {}) else members.get(a, []):
                    group_of.setdefault(n, g)
        attrs = []
        for n, a in sorted((c["attributes"] or {}).items(), key=lambda kv: kv[1]["order"]):
            t, meta = a["attrType"], a.get("metadata", {})
            if kind == "world" and n in ("on", "mb"):
                continue  # set by the extension
            e = {"name": n, "type": t, "label": meta.get("label", n.replace("_", " ")),
                 "comment": meta.get("comment", ""), "group": group_of.get(n, "")}
            if t == "SceneObject*":
                if a.get("interface") not in SOCKET_INTERFACES:
                    continue
                e["socket"] = SOCKET_INTERFACES[a["interface"]]
            elif t in VALUE_TYPES:
                e["default"] = a["default"]
                e["bindable"] = bool(a.get("bindable"))
            else:
                continue
            for k in ("enum", "filename"):
                if k in a:
                    e[k] = sorted(a["enum"].items(), key=lambda kv: kv[1]) if k == "enum" else True
            if _enable_if(meta):
                e["enable_if"] = _enable_if(meta)
            if disable := _disable_when(meta, f"{name}.{n}"):
                e["disable_when"] = disable
            for k in ("min", "max"):
                if k in meta and t in ("Float", "Int"):
                    e[k] = _number(meta[k])
            attrs.append(e)
        out.append({"class": name, "kind": kind, "attrs": attrs})
    return out


def main():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "builtin.json"
        subprocess.run(["rdl2_json_exporter.exe", "--builtin", "--out", str(path)], check=True)
        sv = json.loads(path.read_text())["scene_classes"]["SceneVariables"]
        path = Path(tmp) / "dsos.json"
        subprocess.run(["rdl2_json_exporter.exe", "--dso_path", os.environ["RDL2_DSO_PATH"], "--out", str(path)],
                       check=True)
        classes = shader_nodes(json.loads(path.read_text())["scene_classes"])
    for out, filters in ((NODES_OUT, False), (FILTERS_OUT, True)):
        found = [c for c in classes if (c["kind"] == "filter") == filters]
        out.write_text(json.dumps(found, indent=None, separators=(",", ":")) + "\n")
        print(f"{out}: {len(found)} classes")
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
