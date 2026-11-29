# Camera settings Blender's Hydra export can't carry, sent as "moonray:camera:<attr>" render settings that
# hdMoonray's Camera.cc applies to the render camera ("moonray:camera:class" picks the MoonRay camera class).
import math

# Every key, every time: Hydra keeps settings it was given, so a value that goes back to default must be sent too.
DEFAULTS = {'class': '', 'bokeh': False, 'bokeh_sides': 0, 'bokeh_angle': 0.0,
            'min_latitude': -90.0, 'max_latitude': 90.0, 'min_longitude': -180.0, 'max_longitude': 180.0,
            'mapping': 'equidistant', 'format': 'circular', 'fov': 180.0, 'zoom': 1.0}


def _panorama(cam, render):
    """MoonRay class and attributes for a Cycles panoramic camera, or None if MoonRay has no equivalent."""
    t = cam.panorama_type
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


def camera_settings(scene, engine_type, context):
    s = dict(DEFAULTS)
    obj = scene.camera
    in_camera = engine_type != 'VIEWPORT' or (
        context is not None and getattr(context, 'region_data', None) is not None and
        context.region_data.view_perspective == 'CAMERA')
    if obj is not None and obj.type == 'CAMERA':
        cam = obj.data
        # Blender's Hydra export sends the f-stop multiplied by 100.
        s['dof_aperture'] = cam.dof.aperture_fstop
        if in_camera:
            if cam.dof.use_dof and cam.dof.aperture_blades >= 3:
                s.update(bokeh=True, bokeh_sides=cam.dof.aperture_blades,
                         bokeh_angle=math.degrees(cam.dof.aperture_rotation))
            if cam.type == 'PANO':
                pano = _panorama(cam, scene.render)
                if pano:
                    s.update(pano)
                elif cam.panorama_type not in _warned:
                    _warned.add(cam.panorama_type)
                    print(f"MoonRay: {cam.panorama_type} panoramas have no MoonRay camera; rendering perspective")
    return {f'moonray:camera:{k}': v for k, v in s.items()}
