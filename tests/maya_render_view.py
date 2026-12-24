# Maya's window with MoonRay: Render Settings, the Render View, cancelling, sequences, new and saved scenes, unloading.
# Opens Maya. tests/run.py starts this file with mayapy; it starts maya.exe, which runs it again. Images and the Script
# Editor's text (script_editor.txt) go to $MOONRAY_TEST_OUT. Takes no mouse or keyboard: Esc is posted to Maya's window.
import glob
import os
import subprocess
import sys
import time
import traceback

HERE = os.path.abspath(__file__).replace("\\", "/")
out = os.environ["MOONRAY_TEST_OUT"].replace("\\", "/")
LOG, RESULTS = out + "/script_editor.txt", out + "/results.txt"
EXIT_SECONDS = int(os.environ.get("MOONRAY_TEST_EXIT_SECONDS", "60"))  # Maya takes a few to quit
THREADS = int(os.environ.get("MOONRAY_TEST_THREADS", "4"))

if not os.environ.get("MOONRAY_TEST_IN_MAYA"):
    for old in (LOG, RESULTS):
        if os.path.exists(old):
            os.remove(old)
    env = dict(os.environ, MOONRAY_TEST_IN_MAYA="1", MAYA_DISABLE_CIP="1", MAYA_DISABLE_CER="1", MAYA_NO_HOME="1",
               MAYA_NO_HOME_ICON="1", TEMP=out + "/temp", TMP=out + "/temp")
    os.makedirs(out + "/temp", exist_ok=True)
    maya = os.path.join(os.path.dirname(sys.executable), "maya.exe")
    command = f"python(\"exec(compile(open('{HERE}', encoding='utf-8').read(), '{HERE}', 'exec'), {{'__name__': 'gui', '__file__': '{HERE}'}})\")"
    sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)) + "/dcc/maya/scripts")
    from moonray_job import Job
    process = subprocess.Popen([maya, "-command", command], env=env)
    job = Job(kill_on_close=True)  # Maya ends with this process, however that ends
    job.add(process)
    end, text, done = time.time() + 1500, "", None
    while process.poll() is None and time.time() < end:  # a dialog could wait for an answer
        time.sleep(0.5)
        if not done and os.path.exists(RESULTS):
            text = open(RESULTS, encoding="utf-8").read()
            if "\nDONE" in text:
                done = time.time()
                end = done + EXIT_SECONDS
    hung = process.poll() is None
    took = f"{time.time() - done:.1f} s after its results" if done else "without all its results"
    if hung:
        job.stop()
    code = process.wait()
    print(open(RESULTS, encoding="utf-8").read() if os.path.exists(RESULTS) else "Maya wrote no results")
    print("FAIL maya.exe hung," if hung else "maya.exe ended", took, "exit code", hex(code & 0xFFFFFFFF))
    if hung or code or not done or "FAIL" in text:
        sys.exit(1)
    print("MOONRAY_TEST_OK")
    sys.exit(0)

import maya.api.OpenMaya as om
import maya.cmds as cmds
import maya.mel as mel
import maya.utils

GLOBALS = "defaultRenderGlobals"
messages, results = [], []
om.MCommandMessage.addCommandOutputCallback(lambda text, kind, _: messages.append(text))


def check(what, ok, note=""):
    results.append(ok)
    with open(RESULTS, "a", encoding="utf-8") as f:
        f.write(f"{'ok  ' if ok else 'FAIL'} {what} {note}\n")


def said(text):
    return any(text in m for m in messages)


def widget(name):
    from shiboken6 import wrapInstance
    from PySide6.QtWidgets import QWidget
    from maya import OpenMayaUI
    pointer = OpenMayaUI.MQtUtil.findControl(name) or OpenMayaUI.MQtUtil.findWindow(name)
    return wrapInstance(int(pointer), QWidget)


def shoot(name, control):
    """A screenshot of a window of Maya's."""
    cmds.refresh()
    window = widget(control).window()
    window.screen().grabWindow(window.winId()).save(f"{out}/{name}.png")


def drag_region(x0, y0, x1, y1):
    """The render region, as dragged in the Render View: a script can't set it."""
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QApplication, QWidget
    window = widget("renderView").window()
    canvas = next(w for w in window.findChildren(QWidget)
                  if w.metaObject().className() == "QmayaGLWidget" and w.isVisible())
    for kind, x, y, button, buttons in ((QEvent.MouseButtonPress, x0, y0, Qt.LeftButton, Qt.LeftButton),
                                        (QEvent.MouseMove, x1, y1, Qt.NoButton, Qt.LeftButton),
                                        (QEvent.MouseButtonRelease, x1, y1, Qt.LeftButton, Qt.NoButton)):
        point = QPointF(x, y)
        QApplication.sendEvent(canvas, QMouseEvent(kind, point, QPointF(canvas.mapToGlobal(point.toPoint())), button,
                                                   buttons, Qt.NoModifier))


def color(rgb, name):
    shader = cmds.shadingNode("standardSurface", asShader=True)
    cmds.setAttr(shader + ".baseColor", *rgb, type="double3")
    group = cmds.sets(renderable=True, noSurfaceShader=True, empty=True)
    cmds.connectAttr(shader + ".outColor", group + ".surfaceShader")
    cmds.sets(name, edit=True, forceElement=group)


def scene():
    cmds.file(new=True, force=True)
    cmds.polyPlane(width=30, height=30, name="floor")
    ball = cmds.polySphere(name="ball")[0]
    cmds.setKeyframe(ball, attribute="translateX", time=1, value=-2)
    cmds.setKeyframe(ball, attribute="translateX", time=3, value=2)
    cmds.move(0, 1, 0, ball)
    color((0.8, 0.05, 0.02), ball)
    ring = cmds.polyTorus(name="ring")[0]
    cmds.move(0, 1, -4, ring)
    color((0.05, 0.2, 0.8), ring)
    cmds.directionalLight(rotation=(-50, 30, 0), intensity=3)
    cmds.viewPlace("persp", eyePoint=(0, 5, 14), lookAt=(0, 0.5, 0), upDirection=(0, 1, 0))
    cmds.currentTime(2)
    settings()


def settings(samples=2):
    mel.eval("setCurrentRenderer moonray")
    import moonray_maya
    moonray_maya.ensure_settings()
    cmds.setAttr(GLOBALS + ".moonray_pixel_samples", samples)
    cmds.setAttr(GLOBALS + ".moonray_threads", THREADS)
    cmds.setAttr("defaultResolution.width", 480)
    cmds.setAttr("defaultResolution.height", 270)


def render(mode="render", view="renderView"):
    """Render as the Render View's buttons do. Returns the seconds it took."""
    messages.clear()
    start = time.time()
    mel.eval(f'renderWindowRenderRegion "{view}"' if mode == "region" else f'renderWindowRender "{mode}" "{view}"')
    return time.time() - start


def shown(name):
    """The image in the Render View as rows of (r, g, b), 0 to 255."""
    path = f"{out}/{name}_shown"
    for old in glob.glob(glob.escape(path) + "*"):
        os.remove(old)  # or Maya asks whether to replace it
    cmds.setAttr(GLOBALS + ".imageFormat", 32)  # png
    cmds.renderWindowEditor("renderView", edit=True, writeImage=path)
    path = max(glob.glob(glob.escape(path) + "*"), key=os.path.getmtime)
    picture = om.MImage()
    picture.readFromFile(path)
    import ctypes
    w, h = picture.getSize()
    data = ctypes.string_at(picture.pixels(), w * h * 4)
    return [[tuple(data[4 * (y * w + x):4 * (y * w + x) + 3]) for x in range(w)] for y in reversed(range(h))]


def mean(rows):
    pixels = [p for row in rows for p in row]
    return [round(sum(p[c] for p in pixels) / len(pixels), 1) for c in range(3)]


def same(what, name):
    """Checks that the Render View shows the first image again."""
    rows = shown(name)
    differ = [abs(a - b) for x, y in zip(rows, full) for p, q in zip(x, y) for a, b in zip(p, q)]
    check(what, sum(differ) / len(differ) < 0.5,
          f"{mean(rows)}, {sum(map(bool, differ))} of {len(differ)} values differ, by up to {max(differ)}")


def running():
    """The render processes of this Maya."""
    text = subprocess.run(["powershell", "-NoProfile", "-Command", "Get-CimInstance Win32_Process -Filter "
                           f"'ParentProcessId={os.getpid()}' | % Name"], capture_output=True, text=True,
                          creationflags=subprocess.CREATE_NO_WINDOW).stdout.split()
    return [n for n in text if n in ("moonray.exe", "mayapy.exe", "oiiotool.exe", "denoise.exe")]


def escape_after(seconds):
    """Esc, once the last process of a frame has run this long. Maya asks Windows whether the key is down, which takes
    a real key press; this sends the event Maya's window makes of one. Returns what ends it."""
    import moonray_maya
    run = moonray_maya._run

    def press(command, env, log, cancelled):
        start = time.time()

        def poll():
            if "moonray.exe" in command[0] and time.time() - start > seconds:
                from PySide6.QtCore import QEvent, Qt
                from PySide6.QtGui import QKeyEvent
                from PySide6.QtWidgets import QApplication
                window = widget(mel.eval("$tmp = $gMainWindow"))
                QApplication.sendEvent(window, QKeyEvent(QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier))
            return cancelled()
        return run(command, env, log, poll)

    moonray_maya._run = press
    return lambda: setattr(moonray_maya, "_run", run)


# --- the steps: each runs when Maya is idle ---

def load():
    cmds.scriptEditorInfo(historyFilename=LOG, writeHistory=True)
    cmds.loadPlugin("moonrayForMaya")
    check("in the renderer list", "moonray" in cmds.renderer(query=True, namesOfAvailableRenderers=True))
    scene()


def render_settings():
    mel.eval("unifiedRenderGlobalsWindow")


def tabs():
    layout = next(t for t in cmds.lsUI(type="tabLayout", long=True) if "unifiedRenderGlobalsWindow" in t
                  and cmds.tabLayout(t, query=True, visible=True) and cmds.tabLayout(t, query=True, tabLabel=True))
    labels = cmds.tabLayout(layout, query=True, tabLabel=True)
    check("Render Settings tabs", labels[:2] == ["Common", "MoonRay"], labels)
    for i, label in enumerate(labels, 1):
        cmds.tabLayout(layout, edit=True, selectTabIndex=i)
        mel.eval("fillSelectedTabForCurrentRenderer")  # what a click on it does
        cmds.refresh()
        shoot(f"settings_{label}", "unifiedRenderGlobalsWindow")


def first_render():
    mel.eval("RenderViewWindow")
    global full
    seconds = render()
    full = shown("render")
    check("render", mean(full)[0] > 20 and len(full) == 270, f"{seconds:.1f} s, average {mean(full)}")
    shoot("render_view", "renderView")


def region():
    cmds.refresh()
    drag_region(150, 80, 330, 230)
    before = cmds.getAttr(GLOBALS + ".useRenderRegion")
    seconds = render("region")
    rows = shown("region")
    shoot("render_view_region", "renderView")
    left, right, bottom, top = (cmds.getAttr(f"{GLOBALS}.{side}Region") for side in ("left", "right", "bottom", "top"))
    inside = [row[left:right + 1] for row in rows[269 - top:270 - bottom]]
    whole = [row[left:right + 1] for row in full[269 - top:270 - bottom]]
    outside = [row[:left] + row[right + 1:] for row in rows]
    differ = [abs(a - b) for x, y in zip(inside, whole) for p, q in zip(x, y) for a, b in zip(p, q)]
    check("render region", sum(differ) / len(differ) < 0.5 and right - left > 100 and max(mean(outside)) == 0,
          f"{seconds:.1f} s, {left} to {right}, {bottom} to {top}, average {mean(inside)}, "
          f"{sum(map(bool, differ))} of {len(differ)} values differ from the whole image's, by up to {max(differ)}")
    check("render region is put back", cmds.getAttr(GLOBALS + ".useRenderRegion") == before)


def cancel():
    cmds.setAttr(GLOBALS + ".moonray_pixel_samples", 60)
    restore = escape_after(2)
    seconds = render()
    restore()
    left = running()
    check("cancel", said("cancelled") and seconds < 30 and not left, f"{seconds:.1f} s, still running: {left}")
    cmds.setAttr(GLOBALS + ".moonray_pixel_samples", 2)


def again():
    render()
    same("render after a cancelled one", "again")


def ipr():
    render("iprRender")
    check("IPR gives a message", said("IPR"), [m for m in messages if m.strip()][-3:])


def failure():
    """A render that fails must leave Maya's render settings as they were."""
    import moonray_maya
    export = moonray_maya._export
    moonray_maya._export = lambda *_: (_ for _ in ()).throw(RuntimeError("MoonRay: made to fail"))
    try:
        for mode in ("render", "region"):
            render(mode)
            check(f"a failed {mode} shows why", said("made to fail"))
            check(f"a failed {mode} puts the region back", not cmds.getAttr(GLOBALS + ".useRenderRegion"))
    finally:
        moonray_maya._export = export


def sequence():
    for name, value in (("animation", 1), ("startFrame", 1), ("endFrame", 3), ("byFrameStep", 1),
                        ("extensionPadding", 4), ("putFrameBeforeExt", 1), ("outFormatControl", 0)):
        cmds.setAttr(f"{GLOBALS}.{name}", value)
    cmds.setAttr(GLOBALS + ".imageFilePrefix", "seq", type="string")
    global folder
    folder = out + "/sequence"
    os.makedirs(folder)
    cmds.optionVar(stringValue=("RenderSequenceAlternateOutputFileLocation", folder))
    messages.clear()
    mel.eval("renderSequence")
    found = sorted(os.path.basename(p) for p in glob.glob(folder + "/**/*.exr", recursive=True))
    check("render sequence", found == [f"seq.{n:04d}.exr" for n in (1, 2, 3)], found)


def cancel_sequence():
    cmds.setAttr(GLOBALS + ".moonray_pixel_samples", 60)
    restore = escape_after(2)
    messages.clear()
    start = time.time()
    mel.eval("renderSequence")
    seconds = time.time() - start
    restore()
    check("Esc ends the sequence", seconds < 15 and said("render cancelled") and not running(), f"{seconds:.1f} s")
    cmds.setAttr(GLOBALS + ".moonray_pixel_samples", 2)


def batch():
    """Render > Batch Render, which starts another Maya: it needs the plug-in too."""
    cmds.pluginInfo("moonrayForMaya", edit=True, autoload=True)
    cmds.pluginInfo(savePluginPrefs=True)
    cmds.setAttr(GLOBALS + ".imageFilePrefix", "batch", type="string")
    cmds.setAttr(GLOBALS + ".endFrame", 2)
    cmds.file(rename=out + "/batch.ma")
    cmds.file(save=True, type="mayaAscii")
    mel.eval("mayaBatchRender")
    images, end = [], time.time() + 300
    while len(images) < 2 and time.time() < end:
        time.sleep(1)
        images = glob.glob(out + "/maya/projects/default/images/**/batch*.exr", recursive=True)
    names = sorted(os.path.basename(p) for p in images if "partial" not in p)
    check("Batch Render", names == ["batch.0001.exr", "batch.0002.exr"], names)


def new_scene():
    messages.clear()
    cmds.file(new=True, force=True)


def after_new_scene():
    shoot("settings_after_new", "unifiedRenderGlobalsWindow")
    check("File > New says nothing", not [m for m in messages if "rror" in m], [m for m in messages if "rror" in m])
    scene()
    render()
    same("render after File > New", "new")


def unload():
    messages.clear()
    cmds.unloadPlugin("moonrayForMaya")
    check("unload", not cmds.renderer("moonray", exists=True) and cmds.getAttr(GLOBALS + ".currentRenderer") != "moonray",
          cmds.getAttr(GLOBALS + ".currentRenderer"))


def reload():
    shoot("settings_unloaded", "unifiedRenderGlobalsWindow")
    cmds.loadPlugin("moonrayForMaya")
    settings()


def after_reload():
    shoot("settings_reloaded", "unifiedRenderGlobalsWindow")
    render()
    same("render after a reload", "reloaded")


def save():
    cmds.setAttr(GLOBALS + ".moonray_max_depth", 7)
    for kind, extension in (("mayaAscii", "ma"), ("mayaBinary", "mb")):
        cmds.file(rename=f"{out}/saved.{extension}")
        cmds.file(save=True, type=kind)
        cmds.file(new=True, force=True)
        cmds.file(f"{out}/saved.{extension}", open=True, force=True)
        check(f"settings saved in .{extension}", cmds.getAttr(GLOBALS + ".moonray_max_depth") == 7
              and cmds.getAttr(GLOBALS + ".currentRenderer") == "moonray")


def after_save():
    shoot("settings_reopened", "unifiedRenderGlobalsWindow")
    render()
    same("render of a saved scene", "saved")


def other_renderer():
    messages.clear()
    mel.eval("setCurrentRenderer mayaSoftware")


def software_render():
    shoot("settings_software", "unifiedRenderGlobalsWindow")
    render()
    got = mean(shown("software"))
    check("Maya Software still renders", got[0] > 5, got)
    settings()


def back():
    shoot("settings_back", "unifiedRenderGlobalsWindow")
    render()
    same("back on MoonRay", "back")


steps = [load, render_settings, tabs, first_render, region, cancel, again, ipr, failure, sequence, cancel_sequence,
         batch, new_scene, after_new_scene, unload, reload, after_reload, save, after_save, other_renderer, software_render, back]
if os.environ.get("MOONRAY_TEST_STEPS"):  # to work on some of them; load is always first
    steps = [load, *(globals()[n] for n in os.environ["MOONRAY_TEST_STEPS"].split())]


def advance():
    if steps:
        step = steps.pop(0)
        try:
            step()
        except Exception:
            check(step.__name__, False, "\n" + traceback.format_exc())
        cmds.evalDeferred(advance, lowestPriority=True)
        return
    with open(RESULTS, "a", encoding="utf-8") as f:
        f.write(f"{sum(results)}/{len(results)} passed\nDONE\n")
    cmds.scriptEditorInfo(writeHistory=False)
    cmds.file(modified=False)
    cmds.quit(force=True)


cmds.evalDeferred(advance, lowestPriority=True)
