# Camera attributes Blender's Hydra export can't carry; hdMoonray's Camera.cc applies them to the render camera ("class"
# picks the MoonRay camera class).
import functools
import math
import os

import bpy

from . import host, images, objects

P = bpy.props


@objects.tagged
class MoonRayCameraSettings(bpy.types.PropertyGroup):
    bokeh_image: P.PointerProperty(
        type=bpy.types.Image, name="Bokeh Image",
        description="Shape of the lens opening, instead of blades: white lets light through, black doesn't")
    sample_map: P.PointerProperty(
        type=bpy.types.Image, name="Sample Map",
        description="Image over the frame that multiplies Pixel Samples: white is all of them, black one per pixel. "
                    "Values above 1 (float images) add samples. Final renders with uniform sampling only")
    stereo_eye: P.EnumProperty(
        name="Eye", default='CENTER', description="The eye of a stereo pair to render from",
        items=[('CENTER', "Center", "No stereo"), ('LEFT', "Left", ""), ('RIGHT', "Right", "")])
    medium: P.PointerProperty(
        type=bpy.types.Object, name="Inside", poll=lambda self, ob: ob.type == 'MESH',
        description="Object the camera is inside, such as water: what it sees is refracted from the IOR of the "
                    "object's (first) material. Renders in scalar mode, the only one that supports it")
    medium_partly: P.BoolProperty(
        name="Partly Submerged",
        description="Only where the camera looks at or through the object, not in the whole image")


def _warn(cam):
    return lambda message: objects._warn_once(f"camera '{cam.name}': {message}")


def _panorama(cam, render):
    """MoonRay class and attributes for a Cycles panoramic camera, or None if MoonRay has no equivalent."""
    t = cam.panorama_type
    if t == 'EQUIRECTANGULAR' and cam.moonray.stereo_eye != 'CENTER':
        # The eyes turn with the view direction. Its angles are centred on the view direction.
        if abs(cam.latitude_min + cam.latitude_max) > 1e-4 or abs(cam.longitude_min + cam.longitude_max) > 1e-4:
            _warn(cam)("stereo panoramas are centered: only the size of the latitude and longitude ranges is used")
        return {'class': 'DomeMaster3DCamera',
                'FOV_vertical_angle': math.degrees(cam.latitude_max - cam.latitude_min),
                'FOV_horizontal_angle': math.degrees(cam.longitude_max - cam.longitude_min)}
    if t == 'EQUIRECTANGULAR':
        # MoonRay treats exactly the default ranges (+-90, +-180) as its legacy camera, rotated by 90 degrees
        # (SphericalCamera.cc); a tiny nudge keeps the current convention, centred on the view direction like Cycles.
        return {'class': 'SphericalCamera',
                'min_latitude': math.degrees(cam.latitude_min), 'max_latitude': math.degrees(cam.latitude_max),
                'min_longitude': math.degrees(cam.longitude_min),
                'max_longitude': math.degrees(cam.longitude_max) + 1e-4}
    if t == 'FISHEYE_EQUIDISTANT':
        # Cycles stretches the fisheye circle to an ellipse filling the image; MoonRay keeps it round, inscribed
        # (its pixel scale is the same along x and y). They match on square images. MoonRay's circle edge is 90
        # degrees off axis, Cycles' is fov / 2: zoom scales the circle.
        return {'class': 'FisheyeCamera', 'mapping': 'equidistant', 'format': 'circular',
                'fov': math.degrees(cam.fisheye_fov), 'zoom': math.pi / max(cam.fisheye_fov, 1e-3)}
    if t == 'FISHEYE_EQUISOLID':
        # Cycles: r = 2 f sin(theta / 2) on the sensor, so the fitted sensor side spans 4 asin(w / 4f), and the
        # image is cropped to the sensor ("cropped": the circle spans the longer image side, assumed the fitted one).
        # Cycles also blacks out rays past fisheye_fov; MoonRay doesn't.
        sensor = cam.sensor_height if cam.sensor_fit == 'VERTICAL' else cam.sensor_width
        fov = 4 * math.asin(min(1.0, sensor / (4 * cam.fisheye_lens)))
        return {'class': 'FisheyeCamera', 'mapping': 'equisolid angle', 'format': 'cropped',
                'fov': math.degrees(fov)}
    return None


_warned = set()


@functools.lru_cache(maxsize=16)
def _brightest(path, mtime):
    """The largest value MoonRay finds in a sample map, None if it can't read the file."""
    import numpy as np
    import OpenImageIO as oiio
    buf = oiio.ImageBuf(path)
    if buf.has_error or buf.nchannels not in (1, 3, 4):
        return None
    pixels = np.asarray(buf.get_pixels(oiio.FLOAT)).reshape(-1, buf.nchannels)
    return float((pixels if buf.nchannels == 1 else pixels[:, :3] @ (0.2126, 0.7152, 0.0722)).max())


def _sample_map(cam, scene):
    """The file of the sample map, or None if it can't be used."""
    warn, s = _warn(cam), scene.moonray
    if s.sampling_mode != 'uniform':
        return None  # MoonRay ignores it
    if scene.render.use_border:
        warn("the sample map is not used with a render region: MoonRay would squeeze it into the region")
        return None
    texture = images.texture(cam.moonray.sample_map, warn)
    if not texture:
        return None
    path = texture['asset']
    try:
        most = _brightest(path, os.path.getmtime(path))
    except OSError:
        most = None
    if most is None:  # MoonRay would stop the render
        warn(f"the sample map {path} can't be read; it needs 1, 3 or 4 channels")
        return None
    # The brightest pixel sets the length of the whole render, and pixel_samples is a square root.
    # shortcut: before MoonRay resizes the map, which can darken a few lone bright pixels below this.
    if most * s.pixel_samples ** 2 < 1:
        warn("the sample map is too dark to give any pixel a sample; not used")
        return None
    return path


def _medium(cam, depsgraph, materials):
    """The camera attributes for being inside an object. Its material in materials gets a priority."""
    s, warn = cam.moonray, _warn(cam)
    ob = next((i for i in depsgraph.ids if isinstance(i, bpy.types.Object) and i.original == s.medium.original), None)
    if ob is None or ob.type != 'MESH' or not len(ob.data.polygons):
        warn(f"'{s.medium.name}' is not rendered, so the camera can't be inside it")
        return {}
    # shortcut: only the first of the object's materials; MoonRay takes one per camera.
    slot = objects.submesh_slots(ob.data, len(ob.material_slots))[0][0]
    material = ob.material_slots[slot].material if ob.material_slots else None
    surface = (materials['material'].get(material) or {}).get('surface') if material else None
    if not surface or not surface['nodes']:
        warn(f"'{ob.name}' has no material to take an IOR from")
        return {}
    params = surface['nodes'][-1].setdefault('params', {})
    # With priority 0 MoonRay never takes the ray out of the medium again: no refraction at the water's surface.
    params['priority'] = params.get('priority') or 1
    out = {'mediumMaterial': host.address(material)}
    if s.medium_partly:
        out['mediumGeometry'] = host.address(ob, 0)
    return out


def camera_overrides(depsgraph, engine_type, context, materials):
    """What the scene's camera asks for beyond MoonRay's defaults. materials: from export.material_overrides."""
    scene, s, render = depsgraph.scene_eval, {}, {}
    obj = scene.camera
    in_camera = engine_type != 'VIEWPORT' or (
        context is not None and getattr(context, 'region_data', None) is not None and
        context.region_data.view_perspective == 'CAMERA')
    if obj is not None and obj.type == 'CAMERA':
        cam = obj.data
        # Blender's Hydra export sends the f-stop multiplied by 100.
        s['dof_aperture'] = cam.dof.aperture_fstop
        if in_camera:
            m = cam.moonray
            image = m.bokeh_image if cam.dof.use_dof else None
            # The path itself: MoonRay reads this image like a light's, not as a texture.
            image = image and images.texture(image, _warn(cam))
            if image:
                s.update(bokeh=True, bokeh_image=image['asset'])
            elif cam.dof.use_dof and cam.dof.aperture_blades >= 3:
                s.update(bokeh=True, bokeh_sides=cam.dof.aperture_blades,
                         bokeh_angle=math.degrees(cam.dof.aperture_rotation))
            if m.stereo_eye != 'CENTER':
                s.update(stereo_view=f'{m.stereo_eye.lower()} view',
                         stereo_interocular_distance=cam.stereo.interocular_distance,
                         stereo_convergence_distance=cam.stereo.convergence_distance)
            if m.sample_map and engine_type == 'FINAL':
                s['pixel_sample_map'] = _sample_map(cam, scene) or ''
            if m.medium:
                medium = _medium(cam, depsgraph, materials)
                s.update(medium)
                if medium:
                    render['executionMode'] = 'scalar'
            if cam.type == 'PANO':
                pano = _panorama(cam, scene.render)
                if pano:
                    s.update(pano)
                elif cam.panorama_type not in _warned:
                    _warned.add(cam.panorama_type)
                    print(f"MoonRay: {cam.panorama_type} panoramas have no MoonRay camera; rendering perspective")
    return {'camera': s, 'render': render}


def register():
    bpy.utils.register_class(MoonRayCameraSettings)
    bpy.types.Camera.moonray = P.PointerProperty(type=MoonRayCameraSettings)


def unregister():
    del bpy.types.Camera.moonray
    bpy.utils.unregister_class(MoonRayCameraSettings)
