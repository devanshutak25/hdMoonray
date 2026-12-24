"""MoonRay in the viewport of the real Houdini: opens a Houdini window with preferences of its own, for 5 to 20 minutes.

  python tests/houdini_viewport_gui.py CORE INSTALL_HOUDINI OUT_DIR [step ...]

Switches Solaris' Scene Viewer to MoonRay and edits a scene like a user: transforms, materials, lights, the camera, render
settings, frames, the size of the viewer, other renderers and back, MoonRay's tools of the Tab menu, deleting and undo. It
takes a screenshot after each edit and compares it with the one before. Steps by name run only those (and "start").
Writes the screenshots, results.json and Houdini's log to OUT_DIR. HDMOONRAY_HUSK names the husk.exe of another Houdini.

This file is started twice: by Python, to start Houdini, and in Houdini, by the uiready.py of the new preferences."""
import json
import os
import subprocess
import sys
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
BAD = ('Traceback', 'rror', 'ERROR', 'Fatal', 'Warning')  # in Houdini's log


def launch(core, install, out, steps):
    from package_check import HUSK
    houdini, out = Path(HUSK).with_name('houdini.exe'), out.resolve()
    libs = out / 'houdini22.0/python3.13libs'
    libs.mkdir(parents=True, exist_ok=True)
    (out / 'results.json').unlink(missing_ok=True)
    (libs / 'uiready.py').write_text(f'import runpy, sys\nsys.argv = {[str(__file__), str(out), *steps]!r}\n'
                                     f'runpy.run_path(sys.argv[0], run_name="__main__")\n', 'utf-8')
    env = {**os.environ, 'HOUDINI_USER_PREF_DIR': str(out / 'houdini__HVER__'),
           'HOUDINI_PACKAGE_DIR': str(install.resolve() / 'packages'), 'HOUDINI_TEMP_DIR': str(out),
           'HOUDINI_DISABLE_CONSOLE': '1',  # what it prints goes to the log, not to a window
           'HOUDINI_NO_SPLASH': '1', 'HOUDINI_NO_START_PAGE_SPLASH': '1', 'HOUDINI_ANONYMOUS_STATISTICS': '0'}
    with open(out / 'houdini.log', 'wb') as log:
        process = subprocess.Popen([houdini], env=env, cwd=out, stdin=subprocess.DEVNULL, stdout=log,
                                   stderr=subprocess.STDOUT)
        try:
            code = process.wait(3000)  # a busy machine needs 20 minutes
        except BaseException:
            process.kill()
            raise
    text = (out / 'houdini.log').read_text('utf-8', 'replace')
    results = json.loads((out / 'results.json').read_text()) if (out / 'results.json').is_file() else []
    bad = [line for line in text.splitlines() if any(b in line for b in BAD)]
    failed = [r['name'] for r in results if not r['ok']]
    print(text)
    for name in failed:
        print('FAIL', name)
    for line in bad:
        print('FAIL in the log:', line)
    print(f'exit code {code:#x}, {len(results) - len(failed)}/{len(results)} checks passed')
    if code or failed or bad or not results:
        sys.exit(1)
    print('MOONRAY_TEST_OK')


if len(sys.argv) > 3 and Path(sys.argv[1]).is_dir() and 'hou' not in sys.modules:
    launch(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4:])
    sys.exit()

# --- in Houdini ------------------------------------------------------------------------------------------------
import hou  # noqa: E402
import numpy as np  # noqa: E402

OUT, ONLY = Path(sys.argv[1]), sys.argv[2:]
results, stage = [], hou.node('/stage')
viewer = None


def check(name, ok, **info):
    info = json.loads(json.dumps(info, default=float))
    results.append({'name': name, 'ok': bool(ok), **info})
    print('CHECK', 'ok  ' if ok else 'FAIL', name, info, flush=True)


def pixels(whole=False):
    """The viewport, or the whole window, as floats"""
    from PySide6.QtGui import QImage
    window = hou.qt.mainWindow()
    image = window.screen().grabWindow(window.winId())
    if not whole:
        pane, (width, height) = viewer.qtScreenGeometry(), viewer.curViewport().size()[2:]
        corner = pane.topLeft() - window.geometry().topLeft()
        # Between the toolbars on both sides, at the bottom. Without the renderer and camera menus and the axes.
        image = image.copy(corner.x() + (pane.width() - width) // 2 + 90, corner.y() + pane.height() - height + 45,
                           width - 180, height - 100)
    image = image.toImage().convertToFormat(QImage.Format_RGB888)
    data = np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine())
    return data[:, :image.width() * 3].reshape(image.height(), image.width(), 3) / 255.0


def save(name, a):
    from PySide6.QtGui import QImage
    data = (a * 255).astype(np.uint8).tobytes()
    QImage(data, a.shape[1], a.shape[0], a.shape[1] * 3, QImage.Format_RGB888).save(str(OUT / f'{name}.png'))


def settled(seconds=40):
    """Waits until the image has stopped changing. Generator: yields seconds to wait, returns the image."""
    yield 1.5
    end, last, same = time.time() + seconds, pixels(), 0
    while time.time() < end and same < 3:
        yield 0.7
        now = pixels()
        same = same + 1 if now.shape == last.shape and np.abs(now - last).mean() < 2e-4 else 0
        last = now
    return last


def changed(before, after):
    """The share of the pixels that differ, and their mean colour"""
    if before.shape != after.shape:
        return 1.0, after.mean((0, 1)).tolist()
    mask = np.abs(before - after).max(2) > 0.03
    return float(mask.mean()), after[mask].mean(0).tolist() if mask.any() else [0, 0, 0]


def differs(before, after):
    share, color = changed(before, after)
    return share > 0.003 and after.std() > 0.02, {'changed': share, 'color': color}


def same(before, after):
    """But for the noise"""
    difference = np.abs(before - after).mean() if before.shape == after.shape else 1
    return difference < 0.02 and after.std() > 0.02, {'difference': difference}


def hue(channel):
    def f(before, after):
        share, color = changed(before, after)
        return share > 0.003 and color[channel] > 1.2 * max(c for i, c in enumerate(color) if i != channel), {
            'changed': share, 'color': color}
    return f


def brighter(before, after):
    return after.mean() > before.mean() * 1.02, {'mean': [before.mean(), after.mean()]}


def redder(before, after):
    share = [a[..., 0].mean() / a.mean() for a in (before, after)]
    return share[1] > share[0] * 1.1, {'red': share}


def darker(before, after):
    return after.mean() < before.mean() * 0.98, {'mean': [before.mean(), after.mean()]}


def node(name):
    return stage.node(name)


def build():
    """floor, ball, box (moves over time), camera, two lights, materials, MoonRay render settings"""
    def add(kind, name, **parms):
        new = stage.createNode(kind, name)
        for k, v in parms.items():
            (new.parmTuple if isinstance(v, tuple) else new.parm)(k).set(v)
        return new

    floor = add('cube', 'floor', s=(12, 0.1, 12), t=(0, -1.05, 0))
    ball, box = add('sphere', 'ball', t=(-1.2, 0, 0)), add('cube', 'box', t=(1.4, -0.3, 0), s=(0.7, 0.7, 0.7))
    box.parm('ty').setExpression('-0.3 + 0.05 * ($F - 1)')
    merge = stage.createNode('merge')
    for i, n in enumerate((floor, ball, box)):
        merge.setInput(i, n)
    chain = [merge,
             add('camera', 'cam', t=(0, 1.5, 8), r=(-12, 0, 0), focalLength=25),
             add('light::2.0', 'lamp', t=(2, 4, 3), xn__inputsintensity_i0a=60),
             add('domelight::3.0', 'dome', xn__inputsintensity_i0a=0.3),
             add('materiallibrary', 'materials'),
             add('assignmaterial', 'assign', nummaterials=2, primpattern1='/ball', primpattern2='/box'),
             add('moonray::rendersettings::1.0', 'moonray', camera='/cameras/cam', pixel_samples=2)]
    for a, b in zip(chain, chain[1:]):
        b.setInput(0, a)
    import moonray_vops
    for name in ('red', 'green'):
        subnet = moonray_vops.build(node('materials').createNode('subnet', name))
        shader = next(c for c in subnet.children() if 'DwaBase' in c.type().name())
        shader.parmTuple('albedo').set((0.8, 0.1, 0.1) if name == 'red' else (0.1, 0.8, 0.1))
        node('materials').layoutChildren()
    node('assign').parm('matspecpath1').set('/materials/red')
    node('assign').parm('matspecpath2').set('/materials/green')
    stage.layoutChildren()
    chain[-1].setDisplayFlag(True)


def shader(material):
    return next(c for c in node('materials').node(material).children() if 'DwaBase' in c.type().name())


def renderer(name):
    def edit():
        viewer.setHydraRenderer(name)
        assert viewer.currentHydraRenderer() == name
    return edit


def flip_renderers():
    """Quickly, so that MoonRay is stopped while it starts"""
    for name in ('Houdini VK', 'MoonRay') * 3:
        viewer.setHydraRenderer(name)
        yield 0.4


def camera_from_viewport():
    viewer.curViewport().setCamera('/cameras/cam')


def orbit():
    viewer.curViewport().useDefaultCamera()
    view = viewer.curViewport().defaultCamera()
    view.setTranslation((view.translation()[0] + 1.0, view.translation()[1], view.translation()[2]))


def light_filter():
    new = stage.createNode('moonray::lightfilter::1.0', 'filter')
    new.setInput(0, node('moonray'))
    new.setParms({'lights': '/lights/lamp', 'type': 'IntensityLightFilter'})
    new.parmTuple('intensity_color').set((0.02, 1, 0.02))
    new.setDisplayFlag(True)


def remove_filter():
    node('moonray').setDisplayFlag(True)
    node('filter').destroy()


def split_pane(by):
    viewer.pane().setSplitFraction(viewer.pane().getSplitFraction() + by)


def split(on):
    def edit():
        viewer.setViewportLayout(hou.geometryViewportLayout.DoubleSide if on else hou.geometryViewportLayout.Single)
    return edit


def settings(**parms):
    return lambda: node('moonray').setParms(parms)


def dome_visible():
    dome = node('dome')
    dome.setParms({'xn__inputsintensity_i0a': 0.6, 'xn__moonrayvisible_in_camera_control_7sb': 'set',
                   'xn__moonrayvisible_in_camera_6fb': 'force on'})


def second_viewer():
    """Another MoonRay in the same process: they take turns"""
    tab = hou.ui.curDesktop().createFloatingPaneTab(hou.paneTabType.SceneViewer, size=(700, 500))
    try:
        tab.setPwd(stage)
        tab.setHydraRenderer('MoonRay')
        yield 1
        tab.curViewport().setCamera('/cameras/cam')
        yield 15
        image = hou.qt.mainWindow().screen().grabWindow(tab.qtParentWindow().winId())
        image.save(str(OUT / 'second_viewer.png'))
        middle = image.toImage().scaled(9, 9)
        colors = {middle.pixelColor(x, y).name() for x in range(3, 7) for y in range(4, 8)}
    finally:
        tab.close()
    check('second_viewer_shows', len(colors) > 4, colors=len(colors))


def setup_tool():
    """MoonRay (Setup), as from the viewer's Tab menu"""
    old = set(stage.children())
    viewer.runShelfTool('lop_moonray_setup')
    yield 8  # it runs beside this script, and shows a dialog that waits for ever if its nodes are gone
    new = {n.type().name().split('::')[-2 if '::' in n.type().name() else 0]: n for n in set(stage.children()) - old}
    ok = set(new) == {'rendersettings', 'usdrender_rop'} and new['usdrender_rop'].input(0) == new['rendersettings'] \
        and not any(n.errors() for n in new.values())
    check('setup_tool_nodes', ok, nodes=sorted(new))
    for n in new.values():
        n.destroy()
    node('moonray').setDisplayFlag(True)


def flipbook():
    options, frame = viewer.flipbookSettings().stash(), hou.intFrame()
    options.outputToMPlay(False)
    options.output(str(OUT / 'flipbook.png'))
    options.frameRange((frame, frame))
    options.useResolution(True)
    options.resolution((320, 180))
    viewer.flipbook(viewer.curViewport(), options)
    from PySide6.QtGui import QImage
    image = QImage(str(OUT / 'flipbook.png'))
    colors = {image.pixelColor(x, y).name() for x in range(0, 320, 20) for y in range(0, 180, 20)} if image.width() else set()
    check('flipbook_image', len(colors) > 10, colors=len(colors))


def final_files():
    """The viewport gets the settings of the final render, but must not write over its files"""
    checkpoint, deep = OUT / 'checkpoint.exr', OUT / 'deep.exr'
    for file in checkpoint, deep:
        file.write_bytes(b'of a final render')
    settings(use_checkpoint=True, checkpoint_file=checkpoint.as_posix(), checkpoint_interval=0.1)()
    yield from settled()
    settings(use_checkpoint=False, use_deep=True, deep_file=deep.as_posix())()
    yield from settled()
    settings(use_deep=False)()
    check('final_files_kept', all(f.read_bytes() == b'of a final render' for f in (checkpoint, deep)),
          checkpoint=checkpoint.stat().st_size, deep=deep.stat().st_size)


def undo_delete():
    with hou.undos.group('delete the ball'):
        node('ball').destroy()
    yield 3
    hou.undos.performUndo()


STEPS = [
    ('move_object', lambda: node('ball').parm('tx').set(-2.2), differs),
    ('move_object_back', lambda: node('ball').parm('tx').set(-1.2), differs),
    ('material_color', lambda: shader('red').parmTuple('albedo').set((0.1, 0.1, 0.9)), hue(2)),
    ('material_assign', lambda: node('assign').parm('matspecpath1').set('/materials/green'), hue(1)),
    ('light_move', lambda: node('lamp').parm('tx').set(-3), differs),
    ('light_brighter', lambda: node('lamp').parm('xn__inputsintensity_i0a').set(150), brighter),
    ('light_color', lambda: node('lamp').parmTuple('xn__inputscolor_zta').set((1, 0.2, 0.2)), redder),
    ('light_filter', light_filter, differs),
    ('light_filter_remove', remove_filter, differs),
    ('light_off', lambda: node('lamp').bypass(True), darker),
    ('light_on', lambda: node('lamp').bypass(False), brighter),
    ('dome_off', lambda: node('dome').parm('xn__inputsintensity_i0a').set(0), darker),
    ('dome_visible', dome_visible, brighter),
    ('camera_move', lambda: node('cam').parm('tx').set(1), differs),
    ('camera_lens', lambda: node('cam').parm('focalLength').set(40), differs),
    ('camera_free', orbit, differs),
    ('camera_again', camera_from_viewport, differs),
    ('frame', lambda: hou.setFrame(20), differs),
    ('frame_back', lambda: hou.setFrame(1), differs),
    ('settings_samples', settings(pixel_samples=3), same),
    ('settings_samples_back', settings(pixel_samples=2), same),
    ('final_files', final_files, same),
    ('karma', renderer('Karma CPU'), None),
    ('karma_to_moonray', renderer('MoonRay'), differs),
    ('gl', renderer('Houdini VK'), None),
    ('gl_to_moonray', renderer('MoonRay'), differs),
    ('toggle_quickly', flip_renderers, same),
    ('restart', lambda: viewer.restartRenderer(), same),
    ('resize', lambda: split_pane(-0.15), differs),
    ('resize_back', lambda: split_pane(0.15), differs),
    ('second_viewer', second_viewer, same),
    ('setup_tool', setup_tool, same),
    ('flipbook', flipbook, same),
    ('two_views', split(True), None),
    ('one_view', split(False), None),
    ('delete', lambda: node('ball').destroy(), differs),
    ('undo', lambda: hou.undos.performUndo(), differs),
    ('delete_undo', undo_delete, same),
    ('delete_all', lambda: node('floor').setDisplayFlag(True), None),
]


def script():
    global viewer
    yield 3
    next(d for d in hou.ui.desktops() if d.name() == 'Solaris').setAsCurrent()
    yield 3
    build()
    if pixels(True).std() < 0.01:  # Windows doesn't draw windows then
        return check('screen', False, error='The window is blank: is the screen locked or off?')
    viewer = hou.ui.paneTabOfType(hou.paneTabType.SceneViewer)
    viewer.setPwd(stage)
    viewer.referencePlane().setIsVisible(False)
    viewer.setShowLights(False)
    yield 2
    camera_from_viewport()
    viewer.setHydraRenderer('MoonRay')
    check('listed', viewer.currentHydraRenderer() == 'MoonRay', renderers=viewer.hydraRenderers())
    last = yield from settled()
    save('00_start', last)
    save('00_window', pixels(True))
    check('start', last.std() > 0.05, std=last.std(), mean=last.mean((0, 1)).tolist())
    for i, (name, edit, test) in enumerate(STEPS, 1):
        if ONLY and name not in ONLY:
            continue
        try:
            steps = edit()
            if steps is not None and hasattr(steps, 'send'):
                yield from steps
            now = yield from settled()
            save(f'{i:02}_{name}', now)
            if test is None:
                save(f'{i:02}_{name}_window', pixels(True))
            ok, info = test(last, now) if test else (True, {})
            check(name, ok, **info)
            last = now
        except Exception:
            check(name, False, error=traceback.format_exc())


run, at = script(), time.time() + 2


def tick():
    global at
    if time.time() < at:
        return
    at = float('inf')  # an edit may run Houdini's event loop
    try:
        at = time.time() + next(run)
        return
    except StopIteration:
        pass
    except Exception:
        check('script', False, error=traceback.format_exc())
    hou.ui.removeEventLoopCallback(tick)
    (OUT / 'results.json').write_text(json.dumps(results, indent=1))
    sys.stdout.flush()
    hou.exit(0, suppress_save_prompt=True)


hou.ui.addEventLoopCallback(tick)
