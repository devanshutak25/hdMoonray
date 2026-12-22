# SPDX-License-Identifier: Apache-2.0
"""Maya plug-in: registers the "MoonRay" renderer (Render View, render sequence, batch render)."""

import maya.api.OpenMaya as om


def maya_useNewAPI():
    pass


def initializePlugin(plugin):
    om.MFnPlugin(plugin, 'hdMoonray', '0.1.0', 'Any')
    import moonray_maya
    moonray_maya.register()


def uninitializePlugin(plugin):
    import moonray_maya
    moonray_maya.deregister()
