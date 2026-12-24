# SPDX-License-Identifier: Apache-2.0
"""Image files as the .tx files MoonRay reads. Needs Maya, for its color management and to bake textures."""

import array
import ctypes
import functools
import hashlib
import math
import os
import re
import shutil
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor

import maya.api.OpenMaya as om
import maya.cmds as cmds

from moonray_maya import _short, _temp


class Textures:
    """Converts image files for MoonRay. path() gives where a file will be; write() makes the missing ones."""

    def __init__(self, scene, oiiotool, env):
        self.scene, self.oiiotool, self.env = scene, oiiotool, env
        self.jobs = {}
        self.baked = {}
        self.arguments = {}
        self.managed = cmds.colorManagementPrefs(query=True, cmEnabled=True)
        self.space = cmds.colorManagementPrefs(query=True, renderingSpaceName=True)

    @functools.cached_property
    def folder(self):
        """The cache folder. MoonRay reads its path in the Windows code page: only ASCII is safe."""
        folder = os.environ.get('MOONRAY_TX_CACHE') or os.path.join(_temp(), 'moonray_tx')
        os.makedirs(folder, exist_ok=True)  # only what exists has a short path
        folder = _short(folder)
        if not folder.isascii():
            self.scene.warn(f"textures may render magenta: MoonRay can't read every path with non-ASCII characters, and "
                            f'{folder} has no short one. Set MOONRAY_TX_CACHE to an ASCII folder')
        return folder

    def path(self, path, space, tiles=None):
        """tiles is a regular expression with the UDIM in group 1, for a path with <UDIM>."""
        arguments = self._color(space)
        files = {None: path}
        folder = os.path.dirname(path)
        if tiles:
            found = (re.fullmatch(tiles, name) for name in (os.listdir(folder) if os.path.isdir(folder) else ()))
            files = {m[1]: os.path.join(folder, m[0]) for m in found if m}
        if not files or not all(os.path.isfile(f) for f in files.values()):
            self.scene.warn(f'texture not found: {path}')
            return None
        stamps = [(f, os.path.getmtime(f), os.path.getsize(f)) for _, f in sorted(files.items(), key=str)]
        key = hashlib.sha1(repr((stamps, arguments)).encode()).hexdigest()[:16]
        stem = re.sub(r'[^\w-]', '_', os.path.splitext(os.path.basename(path))[0], flags=re.ASCII)
        target = os.path.join(self.folder, f'{stem}_{key}')
        for tile, f in files.items():
            tx = f'{target}.{tile}.tx' if tile else target + '.tx'
            if not os.path.exists(tx):
                self.jobs[tx] = [f, *arguments]
        # Native separators: MoonRay finds no tiles with a / before the file name on Windows.
        return os.path.normpath(target) + ('.<UDIM>.tx' if tiles else '.tx')

    def _color(self, space):
        """oiiotool arguments from a color space to the rendering space, found by sampling Maya's OCIO config."""
        if not self.managed or space is None:
            return []
        if space not in self.arguments:
            self.arguments[space] = []
            try:
                import PyOpenColorIO as ocio
                config = ocio.Config.CreateFromFile(os.path.expandvars(cmds.colorManagementPrefs(
                    query=True, configFilePath=True).replace('<MAYA_RESOURCES>', '$MAYA_LOCATION/resources')))
                if not config.getColorSpace(space).isData():
                    convert = config.getProcessor(space, self.space).getDefaultCPUProcessor().applyRGB
                    self.arguments[space] = self._sampled(convert, space)
            except Exception as e:
                self.scene.warn(f'textures in "{space}" are used without color conversion: {e}')
        return self.arguments[space]

    @staticmethod
    def _sampled(convert, space):
        """A color space is a curve per channel, then a matrix. 0 and 1 are the same on every curve but a log one."""
        white, grey = convert([1.0] * 3), convert([0.5] * 3)
        if max(map(abs, convert([0.0] * 3))) > 1e-4:
            raise ValueError('only sRGB, gamma and linear encodings are supported')
        middle = grey[1] / white[1]
        columns = [convert([float(i == j) for j in range(3)]) for i in range(3)]
        arguments = []
        if abs(middle - 0.21404) < 1e-3:
            arguments += ['--colorconvert', 'sRGB', 'linear']
        elif abs(middle - 0.5) > 1e-3:
            arguments += ['--powc', '{0},{0},{0},1'.format(round(math.log(middle, 0.5), 4))]
        if any(abs(columns[i][j] - (i == j)) > 1e-3 for i in range(3) for j in range(3)):
            arguments += ['--ccmatrix', ','.join(f'{columns[i][j]:.7f}' for i in range(3) for j in range(3))]
        return arguments and arguments + ['-d', 'half']  # linear values need more than 8 bits

    def generated(self, name, pixels):
        """The .tx of an image as rows from the top, of linear (r, g, b) values."""
        data = array.array('f', (x for row in reversed(pixels) for color in row for x in color)).tobytes()
        return self._stored(name + '.pfm', b'PF\n%d %d\n-1.0\n' % (len(pixels[0]), len(pixels)) + data)

    def _stored(self, name, data, content=None):
        """A file's bytes, kept by content (data unless given): the .tx is made from its path and date."""
        stem, extension = os.path.splitext(name)
        path = os.path.join(self.folder, f'{stem}_{hashlib.sha1(content or data).hexdigest()[:16]}{extension}')
        if not os.path.exists(path):
            partial = f'{path}.{os.getpid()}.partial'
            with open(partial, 'wb') as f:
                f.write(data)
            os.replace(partial, path)
        return self.path(path, None)

    def bake(self, plug):
        """The .tx of what a plug gives over the UV square, in the rendering space, or None if that isn't an image."""
        if plug not in self.baked:
            self.baked[plug] = self._bake(plug) if self._can_bake(plug.split('.')[0]) else None
        return self.baked[plug]

    def _can_bake(self, node):
        nodes = {node, *(cmds.listHistory(node) or ())}
        if any({'texture3d', 'samplerInfo', 'particleSamplerInfo', 'projection'} & {cmds.nodeType(n), *cmds.nodeType(n, inherited=True)}
               for n in nodes):
            return False
        # Maya bakes file textures without color management: colors would come out wrong.
        return not any(cmds.nodeType(n) == 'file' and self._color(self.scene.get(n, 'colorSpace')) for n in nodes)

    def _bake(self, plug):
        modified, selected = cmds.file(query=True, modified=True), cmds.ls(selection=True, long=True)
        undo = cmds.undoInfo(query=True, state=True)
        cmds.undoInfo(stateWithoutFlush=False)
        before = set(cmds.ls(long=True))
        folder = tempfile.mkdtemp(prefix='moonray_bake_')
        try:
            path = os.path.join(folder, 'baked.tif')
            plane = cmds.polyPlane(width=1, height=1, subdivisionsX=1, subdivisionsY=1)[0]
            cmds.convertSolidTx(plug, plane, fileImageName=path.replace('\\', '/'), fileFormat='tif', force=True,
                                resolutionX=1024, resolutionY=1024)
            with open(path, 'rb') as f:
                data = f.read()
            # By its pixels: the file has the time in it.
            image = om.MImage()
            image.readFromFile(path)
            width, height = image.getSize()
            pixels = ctypes.string_at(image.pixels(), width * height * image.depth())
            return self._stored(re.sub(r'\W', '_', plug, flags=re.ASCII) + '.tif', data, pixels)
        except (RuntimeError, OSError) as e:
            self.scene.warn(f"can't bake {plug}: {e}")
            return None
        finally:
            shutil.rmtree(folder, ignore_errors=True)
            new = [n for n in cmds.ls(long=True) if n not in before]
            if new:
                cmds.delete(new)
            cmds.select(selected, replace=True) if selected else cmds.select(clear=True)
            cmds.undoInfo(stateWithoutFlush=undo)
            cmds.file(modified=modified)

    def write(self):
        if not self.jobs:
            return

        def convert(item):
            target, (source, *arguments) = item
            # Written under another name: a second render must not read half a file. Colors stay as the file has them,
            # like in Maya, not multiplied by alpha.
            partial = f'{target[:-3]}.{os.getpid()}.partial.tx'
            run = subprocess.run([self.oiiotool, '--iconfig', 'oiio:UnassociatedAlpha', '1', source, *arguments,
                                  '-otex', partial], env=self.env, capture_output=True, text=True, errors='replace',
                                 creationflags=subprocess.CREATE_NO_WINDOW)
            if run.returncode or not os.path.exists(partial):
                return f"can't convert texture {source}: {(run.stderr or run.stdout).strip()[:300]}"
            os.replace(partial, target)

        with ThreadPoolExecutor(4) as pool:
            for error in pool.map(convert, self.jobs.items()):
                if error:
                    self.scene.warn(error)
