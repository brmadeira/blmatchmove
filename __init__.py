bl_info = {
    "name": "BlMatchmove",
    "author": "Bruno Madeira",
    "version": (1, 0, 0),
    "blender": (4, 0, 0),
    "location": "View3D > Sidebar > Matchmove",
    "description": "ChArUco/Zhang calibration and integration with track, calib and relax",
    "category": "Camera",
}

import os
import random
import shutil
import stat
import subprocess
import tempfile
import threading
import bpy
from bpy.props import (
    BoolProperty,
    CollectionProperty,
    FloatProperty,
    IntProperty,
    StringProperty,
)
from bpy.types import Operator, Panel, PropertyGroup
from bpy_extras.io_utils import ImportHelper
from mathutils import Matrix, Vector

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}
VIDEO_EXTS = {".mp4", ".avi", ".mov", ".mkv", ".webm", ".m4v"}
ALL_EXECUTABLES = (
    "charuco_display",
    "charuco_calibrate",
    "track",
    "calib",
    "relax",
    "defpcl",
    "debug",
    "pclcalib",
)


def ensure_executable_permission(file_path):
    """
    Ensures `file_path` has user executable permission (+x) on POSIX systems
    when owned/writable by the current user. Returns True if executable.
    """
    if not file_path or not os.path.isfile(file_path):
        return False

    if os.name == "nt":
        return True

    if os.access(file_path, os.X_OK):
        return True

    try:
        current_mode = os.stat(file_path).st_mode
        os.chmod(file_path, current_mode | stat.S_IXUSR)
    except OSError:
        pass

    return os.access(file_path, os.X_OK)


def ensure_all_matchmove_binaries_executable():
    """Applies +x to all known Matchmove executables inside ./matchmove/bin."""
    for exe_name in ALL_EXECUTABLES:
        bin_path = get_matchmove_bin_path(exe_name, ensure_exec=False)
        ensure_executable_permission(bin_path)


def get_matchmove_bin_path(exe_name, ensure_exec=True):
    """Returns the full path to an executable inside ./matchmove/bin relative to this file."""
    addon_dir = os.path.dirname(os.path.abspath(__file__))
    bin_path = os.path.join(addon_dir, "matchmove", "bin", exe_name)
    if ensure_exec:
        ensure_executable_permission(bin_path)
    return bin_path


def resolve_writable_output_path(configured_path, fallback_filename):
    """
    Resolves `configured_path` via `bpy.path.abspath` and ensures its parent
    directory exists and is writable. Falls back to a temp directory if needed.
    """
    resolved = bpy.path.abspath(configured_path) if configured_path else ""
    if not resolved or (resolved.startswith("/tmp/") and not bpy.data.filepath):
        temp_base = os.path.join(tempfile.gettempdir(), "matchmove_blender")
        os.makedirs(temp_base, exist_ok=True)
        return os.path.join(temp_base, fallback_filename)

    abs_target = os.path.abspath(resolved)
    parent_dir = os.path.dirname(abs_target) or tempfile.gettempdir()
    try:
        os.makedirs(parent_dir, exist_ok=True)
        if os.access(parent_dir, os.W_OK):
            return abs_target
    except OSError:
        pass

    temp_base = os.path.join(tempfile.gettempdir(), "matchmove_blender")
    os.makedirs(temp_base, exist_ok=True)
    return os.path.join(temp_base, os.path.basename(abs_target) or fallback_filename)


def get_or_create_camera(scene, name="MatchmoveCamera"):
    cam_obj = scene.camera
    if cam_obj is None or cam_obj.type != 'CAMERA':
        cam_data = bpy.data.cameras.new(name)
        cam_obj = bpy.data.objects.new(name, cam_data)
        scene.collection.objects.link(cam_obj)
        scene.camera = cam_obj
    return cam_obj


def _probe_video_metadata(video_path):
    """Returns (width, height, fps, frame_count) using OpenCV if available."""
    width, height, fps, frame_count = 0, 0, 0.0, 0
    try:
        import cv2
        cap = cv2.VideoCapture(video_path)
        if cap.isOpened():
            width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
            height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
            fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
            frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
            cap.release()
    except Exception:
        pass
    return width, height, fps, frame_count


def setup_compositor_video_background(scene, img, total_frames, start_frame=1):
    """
    Configures Blender's Compositor and transparent film so rendered 3D objects
    are composited directly in front of the background video during rendering.
    """
    scene.render.film_transparent = True
    scene.use_nodes = True
    tree = scene.node_tree
    if tree is None:
        return

    nodes = tree.nodes
    links = tree.links
    nodes.clear()

    rl_node = nodes.new(type='CompositorNodeRLayers')
    rl_node.location = (0, 200)

    img_node = nodes.new(type='CompositorNodeImage')
    img_node.location = (-300, -120)
    img_node.image = img
    img_node.use_auto_refresh = True
    img_node.use_cyclic = False
    img_node.frame_duration = int(total_frames)
    img_node.frame_start = int(start_frame)
    img_node.frame_offset = 0

    scale_node = nodes.new(type='CompositorNodeScale')
    scale_node.location = (0, -120)
    scale_node.space = 'RENDER_SIZE'
    scale_node.frame_method = 'STRETCH'

    alpha_over = nodes.new(type='CompositorNodeAlphaOver')
    alpha_over.location = (300, 80)
    alpha_over.premul = 1.0

    comp_node = nodes.new(type='CompositorNodeComposite')
    comp_node.location = (560, 80)

    links.new(img_node.outputs['Image'], scale_node.inputs['Image'])
    links.new(scale_node.outputs['Image'], alpha_over.inputs[1])
    links.new(rl_node.outputs['Image'], alpha_over.inputs[2])
    links.new(alpha_over.outputs['Image'], comp_node.inputs['Image'])


def apply_video_background_to_camera(scene, cam_obj, video_path, start_frame=1):
    """
    Configures `video_path` both as a frame-aligned viewport background image
    on `cam_obj` and in the Compositor so rendered 3D objects appear over the video.
    """
    if not video_path or not os.path.isfile(video_path):
        raise FileNotFoundError(f"Processed video not found: {video_path}")

    abs_video = bpy.path.abspath(video_path)
    width, height, fps, frame_count = _probe_video_metadata(abs_video)

    if width > 0 and height > 0:
        scene.render.resolution_x = width
        scene.render.resolution_y = height
        scene.render.resolution_percentage = 100

    if fps > 0.0:
        scene.render.fps = int(round(fps))
        scene.render.fps_base = round(fps) / fps if round(fps) > 0 else 1.0

    cam_data = cam_obj.data
    cam_data.show_background_images = True

    bg = cam_data.background_images[0] if len(cam_data.background_images) > 0 else cam_data.background_images.new()

    img = bpy.data.images.load(abs_video, check_existing=True)
    img.source = 'MOVIE'
    try:
        img.reload()
    except Exception:
        pass

    if (width <= 0 or height <= 0) and getattr(img, "size", None):
        img_w, img_h = img.size[0], img.size[1]
        if img_w > 0 and img_h > 0:
            scene.render.resolution_x = int(img_w)
            scene.render.resolution_y = int(img_h)
            scene.render.resolution_percentage = 100

    total_frames = frame_count if frame_count > 0 else getattr(img, "frame_duration", 0)
    if total_frames <= 0:
        total_frames = max(scene.frame_end - start_frame + 1, 1)

    bg.source = 'IMAGE'
    bg.image = img
    bg.display_depth = 'BACK'
    bg.alpha = 1.0
    bg.frame_method = 'STRETCH'

    img_user = bg.image_user
    img_user.use_auto_refresh = True
    img_user.use_cyclic = False
    img_user.frame_duration = int(total_frames)
    img_user.frame_start = int(start_frame)
    img_user.frame_offset = 0

    scene.frame_start = int(start_frame)
    if scene.frame_end < start_frame + int(total_frames) - 1:
        scene.frame_end = start_frame + int(total_frames) - 1

    setup_compositor_video_background(scene, img, total_frames, start_frame=start_frame)


def parse_intrinsics_txt(filepath):
    """Reads a 3x3 intrinsic matrix from a text file."""
    rows = []
    with open(filepath, "r", encoding="utf-8") as f:
        for line in f:
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            vals = [float(x) for x in stripped.replace(",", " ").split()]
            if len(vals) == 3:
                rows.append(vals)
            if len(rows) == 3:
                break
    if len(rows) != 3:
        raise ValueError(f"Could not read 3x3 matrix from {filepath}")
    return rows


def parse_camera_poses(filepath):
    """
    Reads files where each block starts with 'Frame %i', followed by:
    - 9 rotation matrix entries (row by row)
    - 3 translation vector entries
    Blank lines between blocks or between rotation and translation are ignored.
    """
    poses = []
    current_frame = None
    rot_vals = []
    trans_vals = []

    def _flush_pose():
        if current_frame is not None and len(rot_vals) == 9 and len(trans_vals) == 3:
            R_wc = Matrix((
                (rot_vals[0], rot_vals[1], rot_vals[2]),
                (rot_vals[3], rot_vals[4], rot_vals[5]),
                (rot_vals[6], rot_vals[7], rot_vals[8]),
            ))
            t_wc = Vector((trans_vals[0], trans_vals[1], trans_vals[2]))
            poses.append((current_frame, R_wc, t_wc))

    with open(filepath, "r", encoding="utf-8") as f:
        for raw_line in f:
            line = raw_line.strip()
            if not line:
                continue

            if line.lower().startswith("frame"):
                _flush_pose()
                parts = line.split()
                if len(parts) >= 2:
                    try:
                        current_frame = int(float(parts[1]))
                    except ValueError:
                        current_frame = len(poses)
                else:
                    current_frame = len(poses)
                rot_vals = []
                trans_vals = []
                continue

            if current_frame is None:
                continue

            try:
                val = float(line.replace(",", "."))
            except ValueError:
                continue

            if len(rot_vals) < 9:
                rot_vals.append(val)
            elif len(trans_vals) < 3:
                trans_vals.append(val)

    _flush_pose()
    return poses


def apply_camera_to_blender(scene, cam_obj, K, poses, sensor_width_mm=36.0, video_resolution=None):
    """
    Applies intrinsics (K) and extrinsic poses to the Blender camera.
    Matchmove convention: X right, Y down, Z forward.
    Blender camera local convention: X right, Y up, -Z forward.
    """
    fx = K[0][0]
    cx = K[0][2]
    cy = K[1][2]

    if video_resolution and video_resolution[0] > 0 and video_resolution[1] > 0:
        res_x, res_y = int(video_resolution[0]), int(video_resolution[1])
        scene.render.resolution_x = res_x
        scene.render.resolution_y = res_y
        scene.render.resolution_percentage = 100
    else:
        res_x = scene.render.resolution_x
        res_y = scene.render.resolution_y

    cam_data = cam_obj.data
    cam_data.sensor_fit = 'HORIZONTAL'
    cam_data.sensor_width = sensor_width_mm
    cam_data.lens = (fx * sensor_width_mm) / max(res_x, 1)

    max_dim = max(res_x, res_y, 1)
    cam_data.shift_x = (0.5 * res_x - cx) / max_dim
    cam_data.shift_y = (cy - 0.5 * res_y) / max_dim

    C_world = Matrix((
        (1.0, 0.0, 0.0, 0.0),
        (0.0, 0.0, 1.0, 0.0),
        (0.0, -1.0, 0.0, 0.0),
        (0.0, 0.0, 0.0, 1.0),
    ))

    C_cam = Matrix((
        (1.0, 0.0, 0.0, 0.0),
        (0.0, -1.0, 0.0, 0.0),
        (0.0, 0.0, -1.0, 0.0),
        (0.0, 0.0, 0.0, 1.0),
    ))

    for frame, R_wc, t_wc in poses:
        M_wc = Matrix((
            (R_wc[0][0], R_wc[0][1], R_wc[0][2], t_wc.x),
            (R_wc[1][0], R_wc[1][1], R_wc[1][2], t_wc.y),
            (R_wc[2][0], R_wc[2][1], R_wc[2][2], t_wc.z),
            (0.0, 0.0, 0.0, 1.0),
        ))
        M_cw_mm = M_wc.inverted()
        M_cw_blender = C_world @ M_cw_mm @ C_cam.inverted()

        scene.frame_set(frame)
        cam_obj.matrix_world = M_cw_blender
        cam_obj.keyframe_insert(data_path="location", frame=frame)
        cam_obj.keyframe_insert(data_path="rotation_euler", frame=frame)

    cam_data.keyframe_insert(data_path="lens", frame=poses[0][0] if poses else 1)


def _convert_video_to_720p_cv2(video_path, out_video_path, target_h=720):
    """Converts a video to 720p height preserving aspect ratio via OpenCV."""
    import cv2

    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        raise RuntimeError(f"Could not open video with OpenCV: {video_path}")

    writer = None
    try:
        orig_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        orig_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        fps = cap.get(cv2.CAP_PROP_FPS)
        if not fps or fps <= 0:
            fps = 30.0

        if orig_w <= 0 or orig_h <= 0:
            raise RuntimeError("Invalid resolution in video file.")

        scale = target_h / float(orig_h)
        new_w = max(2, int(round(orig_w * scale)))
        if new_w % 2 != 0:
            new_w += 1
        new_h = target_h

        ext = os.path.splitext(out_video_path)[1].lower()
        fourcc_str = "mp4v" if ext in {".mp4", ".m4v", ".mov"} else "XVID"
        fourcc = cv2.VideoWriter_fourcc(*fourcc_str)
        writer = cv2.VideoWriter(out_video_path, fourcc, fps, (new_w, new_h))
        if not writer.isOpened():
            raise RuntimeError(f"Could not create 720p video at: {out_video_path}")

        interp = cv2.INTER_AREA if new_h < orig_h else cv2.INTER_CUBIC
        wrote_any = False
        while True:
            ok, frame = cap.read()
            if not ok or frame is None:
                break
            resized = cv2.resize(frame, (new_w, new_h), interpolation=interp)
            writer.write(resized)
            wrote_any = True

        if not wrote_any:
            raise RuntimeError("No frames were written during 720p conversion.")
    finally:
        cap.release()
        if writer is not None:
            writer.release()


def _convert_video_to_720p_ffmpeg(video_path, out_video_path, target_h=720):
    """Fallback via ffmpeg to convert video to 720p preserving aspect ratio."""
    if shutil.which("ffmpeg") is None:
        raise RuntimeError(
            "Neither 'cv2' (OpenCV) nor 'ffmpeg' is available to convert video to 720p."
        )

    cmd = [
        "ffmpeg",
        "-y",
        "-i",
        video_path,
        "-vf",
        f"scale=-2:{target_h}",
        "-c:a",
        "copy",
        out_video_path,
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0 or not os.path.isfile(out_video_path):
        err = (res.stderr or "").strip() or f"code {res.returncode}"
        raise RuntimeError(f"Failed to convert video to 720p via ffmpeg: {err}")


def convert_video_to_720p(video_path, out_dir=None, out_filename=None, target_h=720):
    """
    Converts `video_path` to 720p (720px height, preserving aspect ratio).
    Returns `(temp_dir_if_created, converted_video_path)`.
    """
    if not os.path.isfile(video_path):
        raise FileNotFoundError(f"Video file not found: {video_path}")

    owns_temp = out_dir is None
    work_dir = out_dir if out_dir is not None else tempfile.mkdtemp(prefix="mm_720p_")
    os.makedirs(work_dir, exist_ok=True)

    ext = os.path.splitext(video_path)[1].lower()
    if ext not in VIDEO_EXTS:
        ext = ".mp4"
    filename = out_filename if out_filename else f"video_720p{ext}"
    out_video_path = os.path.join(work_dir, filename)

    try:
        try:
            import cv2  # noqa: F401
            _convert_video_to_720p_cv2(video_path, out_video_path, target_h=target_h)
        except Exception:
            _convert_video_to_720p_ffmpeg(video_path, out_video_path, target_h=target_h)
        return (work_dir if owns_temp else None), out_video_path
    except Exception:
        if owns_temp and os.path.isdir(work_dir):
            shutil.rmtree(work_dir, ignore_errors=True)
        raise


def _sample_video_with_cv2(video_path, out_dir, stratum_sec=0.5, rng=None):
    """Uniformly samples 1 frame per `stratum_sec` second stratum using OpenCV."""
    import cv2

    if rng is None:
        rng = random.Random()

    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        raise RuntimeError(f"Could not open video with OpenCV: {video_path}")

    try:
        fps = cap.get(cv2.CAP_PROP_FPS)
        frame_count = cap.get(cv2.CAP_PROP_FRAME_COUNT)
        if fps is None or fps <= 0:
            raise RuntimeError("Invalid FPS in video file.")

        duration = (frame_count / fps) if (frame_count and frame_count > 0) else 0.0
        if duration <= 0.0:
            frames = []
            while True:
                ok, frame = cap.read()
                if not ok:
                    break
                frames.append(frame)
            if not frames:
                raise RuntimeError("No frames found in video.")
            duration = len(frames) / fps
            sampled_paths = []
            idx = 0
            t_start = 0.0
            while t_start < duration:
                t_end = min(t_start + stratum_sec, duration)
                t_sample = rng.uniform(t_start, t_end)
                f_idx = min(max(int(round(t_sample * fps)), 0), len(frames) - 1)
                out_path = os.path.join(out_dir, f"stratum_{idx:04d}.png")
                if not cv2.imwrite(out_path, frames[f_idx]):
                    raise RuntimeError(f"Failed to save frame to {out_path}")
                sampled_paths.append(out_path)
                idx += 1
                t_start += stratum_sec
            return sampled_paths

        sampled_paths = []
        idx = 0
        t_start = 0.0
        while t_start < duration:
            t_end = min(t_start + stratum_sec, duration)
            t_sample = rng.uniform(t_start, t_end)
            target_frame = min(max(int(round(t_sample * fps)), 0), int(frame_count) - 1)

            cap.set(cv2.CAP_PROP_POS_FRAMES, target_frame)
            ok, frame = cap.read()
            if not ok or frame is None:
                cap.set(cv2.CAP_PROP_POS_MSEC, t_sample * 1000.0)
                ok, frame = cap.read()

            if ok and frame is not None:
                out_path = os.path.join(out_dir, f"stratum_{idx:04d}.png")
                if not cv2.imwrite(out_path, frame):
                    raise RuntimeError(f"Failed to save frame to {out_path}")
                sampled_paths.append(out_path)

            idx += 1
            t_start += stratum_sec

        if not sampled_paths:
            raise RuntimeError("No frames could be sampled from video.")
        return sampled_paths
    finally:
        cap.release()


def _sample_video_with_ffmpeg(video_path, out_dir, stratum_sec=0.5, rng=None):
    """Fallback using ffmpeg to extract 1 frame per `stratum_sec` second stratum."""
    if shutil.which("ffmpeg") is None:
        raise RuntimeError(
            "Neither 'cv2' (OpenCV) nor 'ffmpeg' is available in Blender's Python or PATH."
        )

    if rng is None:
        rng = random.Random()

    probe_cmd = ["ffmpeg", "-i", video_path]
    probe = subprocess.run(probe_cmd, capture_output=True, text=True)
    duration = None
    for line in (probe.stderr or "").splitlines():
        line_s = line.strip()
        if "Duration:" in line_s:
            try:
                part = line_s.split("Duration:", 1)[1].split(",", 1)[0].strip()
                h, m, s = part.split(":")
                duration = float(h) * 3600.0 + float(m) * 60.0 + float(s)
            except Exception:
                pass
            break

    if not duration or duration <= 0.0:
        raise RuntimeError("Could not determine video duration via ffmpeg.")

    sampled_paths = []
    idx = 0
    t_start = 0.0
    while t_start < duration:
        t_end = min(t_start + stratum_sec, duration)
        t_sample = rng.uniform(t_start, t_end)
        out_path = os.path.join(out_dir, f"stratum_{idx:04d}.png")
        cmd = [
            "ffmpeg",
            "-y",
            "-ss",
            f"{t_sample:.4f}",
            "-i",
            video_path,
            "-frames:v",
            "1",
            out_path,
        ]
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode == 0 and os.path.isfile(out_path):
            sampled_paths.append(out_path)
        idx += 1
        t_start += stratum_sec

    if not sampled_paths:
        raise RuntimeError("Failed to extract frames from video with ffmpeg.")
    return sampled_paths


def sample_video_stratified(video_path, stratum_sec=0.5, seed=None):
    """
    Splits the video into uniform temporal strata of `stratum_sec` seconds
    (default 0.5s) and extracts 1 frame per stratum.
    Returns `(temp_dir, sampled_image_paths)`.
    """
    if stratum_sec <= 0.0:
        raise ValueError("Stratum duration must be greater than zero.")

    rng = random.Random(seed)
    temp_dir = tempfile.mkdtemp(prefix="charuco_stratified_")

    try:
        try:
            import cv2  # noqa: F401
            paths = _sample_video_with_cv2(video_path, temp_dir, stratum_sec=stratum_sec, rng=rng)
        except ImportError:
            paths = _sample_video_with_ffmpeg(video_path, temp_dir, stratum_sec=stratum_sec, rng=rng)
        return temp_dir, paths
    except Exception:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise


def build_track_cmd(track_bin, video_path, num_points, min_distance):
    """Builds: track A B C (with stdout redirected to F)."""
    return [
        track_bin,
        video_path,
        str(num_points),
        str(min_distance),
    ]


def build_calib_cmd(calib_bin, intrinsics_in, tracks_in, poses_out):
    """Builds: calib I F C."""
    return [
        calib_bin,
        intrinsics_in,
        tracks_in,
        poses_out,
    ]


def build_relax_cmd(relax_bin, intrinsics_in, tracks_in, poses_in, relaxed_out):
    """Builds: relax I F C R."""
    return [
        relax_bin,
        intrinsics_in,
        tracks_in,
        poses_in,
        relaxed_out,
    ]


def resolve_active_poses_file(props):
    """
    Returns the pose file to use:
    - If `use_refined_poses` is enabled and the relaxed file exists, returns `relaxed_poses_file`.
    - Otherwise falls back to `poses_file` (from Pose Estimation), or whichever exists.
    """
    poses_path = bpy.path.abspath(props.poses_file)
    relaxed_path = bpy.path.abspath(props.relaxed_poses_file)

    if props.use_refined_poses and os.path.isfile(relaxed_path):
        return relaxed_path
    if os.path.isfile(poses_path):
        return poses_path
    if os.path.isfile(relaxed_path):
        return relaxed_path
    return ""


def run_step_with_processing_status(context, cmd, step_label, done_msg, err_prefix, on_success=None):
    """Runs cmd in background and applies scene/UI state safely on the main thread."""
    scene = context.scene
    props = scene.mm_settings
    props.is_processing = True
    props.processing_step = step_label
    props.status_message = f"{step_label}: Processing..."

    state = {"done": False, "ok": False, "msg": ""}

    def _main_thread_poll():
        wm = bpy.context.window_manager
        if wm:
            for window in wm.windows:
                for area in window.screen.areas:
                    if area.type == 'VIEW_3D':
                        area.tag_redraw()

        if state["done"]:
            active_props = bpy.context.scene.mm_settings
            if state["ok"] and on_success is not None:
                on_success(active_props)
            active_props.status_message = state["msg"]
            active_props.is_processing = False
            active_props.processing_step = ""
            return None
        return 0.2

    bpy.app.timers.register(_main_thread_poll, first_interval=0.1)

    def _worker():
        try:
            print(f"[Matchmove Addon] Running {step_label}: {' '.join(cmd)}")
            res = subprocess.run(cmd, capture_output=True, text=True)
            if res.returncode == 0:
                state["ok"] = True
                state["msg"] = done_msg
            else:
                if res.stdout:
                    print(f"[Matchmove Addon] {step_label} stdout:\n{res.stdout}")
                if res.stderr:
                    print(f"[Matchmove Addon] {step_label} stderr:\n{res.stderr}")
                err_lines = [ln.strip() for ln in (res.stderr or "").splitlines() if ln.strip()]
                out_lines = [ln.strip() for ln in (res.stdout or "").splitlines() if ln.strip()]
                detail = err_lines[-1] if err_lines else (out_lines[-1] if out_lines else f"exit code {res.returncode}")
                state["msg"] = f"{err_prefix}: {detail}"
        except Exception as exc:
            print(f"[Matchmove Addon] {step_label} exception: {exc}")
            state["msg"] = f"{err_prefix}: {exc}"
        finally:
            state["done"] = True

    threading.Thread(target=_worker, daemon=True).start()


class MM_SelectedImage(PropertyGroup):
    filepath: StringProperty(subtype='FILE_PATH')


class MM_Settings(PropertyGroup):
    convert_to_720p: BoolProperty(
        name="Convert Videos to 720p",
        description=(
            "Convert ChArUco videos to 720p before Zhang calibration and run "
            "'track' on the 720p converted video when enabled"
        ),
        default=True,
    )
    stratum_seconds: FloatProperty(
        name="Video Stratum (s)",
        description="Duration of each temporal stratum for uniform video sampling (default: 0.5s)",
        default=0.5,
        min=0.05,
        max=60.0,
        precision=2,
    )
    intrinsics_file: StringProperty(
        name="Intrinsics TXT (I)",
        subtype='FILE_PATH',
        default="//intrinsics.txt",
    )
    video_file: StringProperty(
        name="Video File (A)",
        subtype='FILE_PATH',
        default="",
    )
    processed_video_file: StringProperty(
        name="Tracked Background Video",
        subtype='FILE_PATH',
        default="",
    )
    tracks_file: StringProperty(
        name="Features Output (F)",
        subtype='FILE_PATH',
        default="//features.txt",
    )
    poses_file: StringProperty(
        name="Extrinsics Output (C)",
        subtype='FILE_PATH',
        default="//extrinsics.txt",
    )
    relaxed_poses_file: StringProperty(
        name="Relaxed Extrinsics (R)",
        subtype='FILE_PATH',
        default="//extrinsics_relaxed.txt",
    )
    use_refined_poses: BoolProperty(
        name="Use Refined Poses (Relax)",
        description="Use refined poses from Relax when available instead of raw Pose Estimation poses",
        default=False,
    )

    track_num_points: IntProperty(
        name="Num. Points (B)",
        description="Number of points tracked by OpenCV in the track executable",
        default=200,
        min=1,
        max=100000,
    )
    track_min_distance: FloatProperty(
        name="Min. Distance (C)",
        description="Minimum distance to detect new features in the track executable",
        default=20.0,
        min=0.0,
        max=10000.0,
        precision=2,
    )

    is_processing: BoolProperty(
        name="Is Processing",
        default=False,
    )
    processing_step: StringProperty(
        name="Processing Step",
        default="",
    )
    status_message: StringProperty(
        name="Status",
        default="Ready.",
    )

    calib_images: CollectionProperty(type=MM_SelectedImage)


class MM_OT_ShowCharuco(Operator):
    bl_idname = "mm.show_charuco"
    bl_label = "Show ChArUco Pattern"
    bl_description = "Launch the ChArUco pattern display executable"

    def execute(self, context):
        bin_path = get_matchmove_bin_path("charuco_display")
        if not os.path.isfile(bin_path):
            self.report({'ERROR'}, f"Executable not found: {bin_path}")
            return {'CANCELLED'}
        if not os.access(bin_path, os.X_OK):
            self.report({'ERROR'}, f"Executable lacks execute permission: {bin_path}")
            return {'CANCELLED'}
        subprocess.Popen([bin_path])
        return {'FINISHED'}


class MM_OT_SelectAndCalibrate(Operator, ImportHelper):
    bl_idname = "mm.select_and_calibrate"
    bl_label = "Calibrate"
    bl_description = "Select multiple ChArUco pattern images or a video (.mp4, etc.) and run Zhang calibration"

    filter_glob: StringProperty(
        default="*.png;*.jpg;*.jpeg;*.tif;*.tiff;*.bmp;*.webp;*.mp4;*.avi;*.mov;*.mkv;*.webm;*.m4v",
        options={'HIDDEN'},
    )
    files: CollectionProperty(type=bpy.types.OperatorFileListElement)
    directory: StringProperty(subtype='DIR_PATH')

    stratum_seconds: FloatProperty(
        name="Stratum (seconds)",
        description="Length of each temporal stratum when calibrating from video (0.5s = half a second)",
        default=0.5,
        min=0.05,
        max=60.0,
        precision=2,
    )

    @classmethod
    def poll(cls, context):
        return not context.scene.mm_settings.is_processing

    def _collect_selected_paths(self):
        candidates = []
        if self.filepath:
            candidates.append(bpy.path.abspath(self.filepath))

        base_dir = bpy.path.abspath(self.directory) if self.directory else ""
        for elem in self.files:
            if not elem.name:
                continue
            full_p = os.path.join(base_dir, elem.name) if base_dir else bpy.path.abspath(elem.name)
            candidates.append(full_p)

        unique_paths = []
        seen = set()
        for raw_p in candidates:
            norm_p = os.path.normpath(raw_p)
            if norm_p not in seen and os.path.isfile(norm_p):
                seen.add(norm_p)
                unique_paths.append(norm_p)
        return unique_paths

    def draw(self, context):
        props = context.scene.mm_settings
        layout = self.layout
        layout.label(text="Input: Images or Video (.mp4)", icon='FILE_MOVIE')
        layout.prop(props, "convert_to_720p")
        layout.prop(self, "stratum_seconds")

    def execute(self, context):
        props = context.scene.mm_settings
        cal_bin = get_matchmove_bin_path("charuco_calibrate")
        out_txt = resolve_writable_output_path(props.intrinsics_file, "intrinsics.txt")
        props.intrinsics_file = out_txt

        if not os.path.isfile(cal_bin):
            msg = f"Calibration executable not found: {cal_bin}"
            props.status_message = msg
            self.report({'ERROR'}, msg)
            return {'CANCELLED'}
        if not os.access(cal_bin, os.X_OK):
            msg = f"Calibration executable lacks execute permission: {cal_bin}"
            props.status_message = msg
            self.report({'ERROR'}, msg)
            return {'CANCELLED'}

        picked_paths = self._collect_selected_paths()
        if not picked_paths:
            msg = "No valid image or video selected."
            props.status_message = msg
            self.report({'ERROR'}, msg)
            return {'CANCELLED'}

        video_files = [
            p for p in picked_paths if os.path.splitext(p)[1].lower() in VIDEO_EXTS
        ]
        image_files = [
            p for p in picked_paths if os.path.splitext(p)[1].lower() not in VIDEO_EXTS
        ]
        convert_to_720p = props.convert_to_720p
        stratum_sec = self.stratum_seconds

        props.is_processing = True
        props.processing_step = "Zhang"
        props.status_message = "Zhang: processing..."

        state = {"done": False, "msg": ""}

        def _main_thread_poll():
            wm = bpy.context.window_manager
            if wm:
                for window in wm.windows:
                    for area in window.screen.areas:
                        if area.type == 'VIEW_3D':
                            area.tag_redraw()

            if state["done"]:
                active_props = bpy.context.scene.mm_settings
                active_props.status_message = state["msg"]
                active_props.is_processing = False
                active_props.processing_step = ""
                return None
            return 0.2

        bpy.app.timers.register(_main_thread_poll, first_interval=0.1)

        def _worker():
            temp_dirs = []
            calib_inputs = list(image_files)
            sampled_count = 0
            try:
                for vid_path in video_files:
                    active_video = vid_path
                    if convert_to_720p:
                        conv_dir, conv_video = convert_video_to_720p(vid_path, target_h=720)
                        if conv_dir:
                            temp_dirs.append(conv_dir)
                        active_video = conv_video

                    sample_dir, sampled_paths = sample_video_stratified(
                        active_video,
                        stratum_sec=stratum_sec,
                    )
                    temp_dirs.append(sample_dir)
                    sampled_count += len(sampled_paths)
                    calib_inputs.extend(sampled_paths)

                if not calib_inputs:
                    state["msg"] = "No images available for calibration."
                    return

                cmd = [cal_bin, out_txt] + calib_inputs
                res = subprocess.run(cmd, capture_output=True, text=True)
                if res.returncode != 0:
                    err_msg = (res.stderr or res.stdout or "").strip() or f"code {res.returncode}"
                    state["msg"] = f"Calibration failed: {err_msg}"
                    return

                res_tag = " [720p]" if (convert_to_720p and video_files) else ""
                if sampled_count > 0:
                    state["msg"] = (
                        f"Zhang ok{res_tag} ({sampled_count} frames @ {stratum_sec:.2f}s)."
                    )
                else:
                    state["msg"] = f"Zhang ok ({len(calib_inputs)} images)."

            except Exception as exc:
                msg = f"Video/calibration error: {exc}"
                print(f"[Matchmove Addon] {msg}")
                state["msg"] = msg

            finally:
                for d in temp_dirs:
                    if d and os.path.isdir(d):
                        shutil.rmtree(d, ignore_errors=True)
                state["done"] = True

        threading.Thread(target=_worker, daemon=True).start()
        return {'FINISHED'}


class MM_OT_SelectAndTrack(Operator, ImportHelper):
    bl_idname = "mm.select_and_track"
    bl_label = "Tracking (track)"
    bl_description = "Select a video, run feature tracking, and assign the processed video as camera background"
    filter_glob: StringProperty(
        default="*.mp4;*.avi;*.mov;*.mkv;*.webm;*.m4v",
        options={'HIDDEN'},
    )

    @classmethod
    def poll(cls, context):
        return not context.scene.mm_settings.is_processing

    def draw(self, context):
        props = context.scene.mm_settings
        layout = self.layout
        layout.prop(props, "convert_to_720p")

    def execute(self, context):
        scene = context.scene
        props = scene.mm_settings
        props.video_file = self.filepath
        tracks_out = resolve_writable_output_path(props.tracks_file, "features.txt")
        props.tracks_file = tracks_out

        track_bin = get_matchmove_bin_path("track")
        if not os.path.isfile(track_bin):
            self.report({'ERROR'}, f"'track' binary not found: {track_bin}")
            return {'CANCELLED'}
        if not os.access(track_bin, os.X_OK):
            self.report({'ERROR'}, f"'track' binary lacks execute permission: {track_bin}")
            return {'CANCELLED'}

        source_video = bpy.path.abspath(self.filepath)
        target_video = source_video

        try:
            tracks_dir = os.path.dirname(os.path.abspath(tracks_out))
            os.makedirs(tracks_dir, exist_ok=True)

            if props.convert_to_720p:
                ext = os.path.splitext(source_video)[1].lower()
                if ext not in VIDEO_EXTS:
                    ext = ".mp4"
                _, target_video = convert_video_to_720p(
                    source_video,
                    out_dir=tracks_dir,
                    out_filename=f"tracked_720p{ext}",
                    target_h=720,
                )

            props.processed_video_file = target_video

            cmd = build_track_cmd(
                track_bin,
                target_video,
                props.track_num_points,
                props.track_min_distance,
            )

            try:
                print(f"[Matchmove Addon] Running track: {' '.join(cmd)} > {tracks_out}")
                with open(tracks_out, "w", encoding="utf-8") as f_out:
                    res = subprocess.run(cmd, stdout=f_out, stderr=subprocess.PIPE, text=True)
            except OSError as err:
                self.report({'ERROR'}, f"Error writing features file: {err}")
                return {'CANCELLED'}

            if res.returncode != 0:
                if res.stderr:
                    print(f"[Matchmove Addon] track stderr:\n{res.stderr}")
                self.report({'ERROR'}, f"track error: {(res.stderr or '').strip() or res.returncode}")
                return {'CANCELLED'}

            file_size = os.path.getsize(tracks_out) if os.path.isfile(tracks_out) else 0
            if file_size == 0:
                msg = f"track finished but features file is empty: {tracks_out}"
                props.status_message = msg
                self.report({'ERROR'}, msg)
                return {'CANCELLED'}

            cam_obj = get_or_create_camera(scene)
            apply_video_background_to_camera(scene, cam_obj, target_video, start_frame=1)

            res_tag = " (720p)" if props.convert_to_720p else ""
            size_kb = file_size / 1024.0
            props.status_message = f"track ok{res_tag}: {os.path.basename(tracks_out)} ({size_kb:.1f} KB)"
            self.report({'INFO'}, f"Features saved to{res_tag}: {tracks_out} ({file_size} bytes)")
            return {'FINISHED'}

        except Exception as exc:
            msg = f"Error preparing/running track: {exc}"
            props.status_message = msg
            self.report({'ERROR'}, msg)
            return {'CANCELLED'}


class MM_OT_PoseEstimation(Operator):
    bl_idname = "mm.pose_estimation"
    bl_label = "Pose Estimation (calib)"
    bl_description = "Estimate camera poses from intrinsics and tracked features"

    @classmethod
    def poll(cls, context):
        return not context.scene.mm_settings.is_processing

    def execute(self, context):
        props = context.scene.mm_settings
        intrinsics_in = bpy.path.abspath(props.intrinsics_file)
        tracks_in = bpy.path.abspath(props.tracks_file)
        poses_out = resolve_writable_output_path(props.poses_file, "extrinsics.txt")
        props.poses_file = poses_out

        calib_bin = get_matchmove_bin_path("calib")
        if not os.path.isfile(calib_bin):
            msg = f"'calib' binary not found: {calib_bin}"
            props.status_message = msg
            self.report({'ERROR'}, msg)
            return {'CANCELLED'}
        if not os.access(calib_bin, os.X_OK):
            msg = f"'calib' binary lacks execute permission: {calib_bin}"
            props.status_message = msg
            self.report({'ERROR'}, msg)
            return {'CANCELLED'}

        if not os.path.isfile(intrinsics_in) or os.path.getsize(intrinsics_in) == 0:
            msg = f"Intrinsics file missing or empty: {intrinsics_in}. Run Calibrate first."
            props.status_message = msg
            self.report({'ERROR'}, msg)
            return {'CANCELLED'}

        if not os.path.isfile(tracks_in) or os.path.getsize(tracks_in) == 0:
            msg = f"Features file missing or empty: {tracks_in}. Run Tracking (track) first."
            props.status_message = msg
            self.report({'ERROR'}, msg)
            return {'CANCELLED'}

        cmd = build_calib_cmd(calib_bin, intrinsics_in, tracks_in, poses_out)

        def _on_calib_done(active_props):
            active_props.use_refined_poses = False

        run_step_with_processing_status(
            context=context,
            cmd=cmd,
            step_label="calib",
            done_msg=f"calib finished: {os.path.basename(poses_out)}",
            err_prefix="calib error",
            on_success=_on_calib_done,
        )
        self.report({'INFO'}, f"calib started: {cmd}")
        return {'FINISHED'}


class MM_OT_Relax(Operator):
    bl_idname = "mm.relax"
    bl_label = "Relax (relax)"
    bl_description = "Refine/smooth estimated camera poses (optional refinement)"

    @classmethod
    def poll(cls, context):
        return not context.scene.mm_settings.is_processing

    def execute(self, context):
        props = context.scene.mm_settings
        intrinsics_in = bpy.path.abspath(props.intrinsics_file)
        tracks_in = bpy.path.abspath(props.tracks_file)
        poses_in = bpy.path.abspath(props.poses_file)
        relaxed_out = resolve_writable_output_path(props.relaxed_poses_file, "extrinsics_relaxed.txt")
        props.relaxed_poses_file = relaxed_out

        relax_bin = get_matchmove_bin_path("relax")
        if not os.path.isfile(relax_bin):
            msg = f"'relax' binary not found: {relax_bin}"
            props.status_message = msg
            self.report({'ERROR'}, msg)
            return {'CANCELLED'}
        if not os.access(relax_bin, os.X_OK):
            msg = f"'relax' binary lacks execute permission: {relax_bin}"
            props.status_message = msg
            self.report({'ERROR'}, msg)
            return {'CANCELLED'}

        if not os.path.isfile(poses_in) or os.path.getsize(poses_in) == 0:
            msg = f"Pose estimation file missing or empty: {poses_in}. Run Pose Estimation first."
            props.status_message = msg
            self.report({'ERROR'}, msg)
            return {'CANCELLED'}

        cmd = build_relax_cmd(relax_bin, intrinsics_in, tracks_in, poses_in, relaxed_out)

        def _on_relax_done(active_props):
            active_props.use_refined_poses = True

        run_step_with_processing_status(
            context=context,
            cmd=cmd,
            step_label="relax",
            done_msg=f"relax finished: {os.path.basename(relaxed_out)}",
            err_prefix="relax error",
            on_success=_on_relax_done,
        )
        self.report({'INFO'}, "relax started: Processing...")
        return {'FINISHED'}


class MM_OT_MapCamera(Operator):
    bl_idname = "mm.map_camera"
    bl_label = "Map Camera in Blender"
    bl_description = "Apply calibrated intrinsics, poses, and tracked background video to Blender camera"

    @classmethod
    def poll(cls, context):
        return not context.scene.mm_settings.is_processing

    def execute(self, context):
        scene = context.scene
        props = scene.mm_settings
        intrinsics_path = bpy.path.abspath(props.intrinsics_file)

        source_poses = resolve_active_poses_file(props)
        if not source_poses:
            self.report({'ERROR'}, "No pose file found to map. Run Pose Estimation (calib) first.")
            return {'CANCELLED'}
        if not os.path.isfile(intrinsics_path):
            self.report({'ERROR'}, "Intrinsics file not found.")
            return {'CANCELLED'}

        K = parse_intrinsics_txt(intrinsics_path)
        poses = parse_camera_poses(source_poses)
        if not poses:
            self.report({'ERROR'}, "Pose file is empty or invalid.")
            return {'CANCELLED'}

        cam_obj = get_or_create_camera(scene)

        bg_video = bpy.path.abspath(props.processed_video_file) if props.processed_video_file else ""
        if not bg_video and props.video_file:
            bg_video = bpy.path.abspath(props.video_file)

        video_res = None
        if bg_video and os.path.isfile(bg_video):
            first_frame = poses[0][0] if poses else 1
            apply_video_background_to_camera(scene, cam_obj, bg_video, start_frame=first_frame)
            w, h, _, _ = _probe_video_metadata(bg_video)
            if w > 0 and h > 0:
                video_res = (w, h)

        if video_res is None and (scene.render.resolution_x <= 0 or scene.render.resolution_y <= 0):
            video_res = (int(round(2.0 * K[0][2])), int(round(2.0 * K[1][2])))

        apply_camera_to_blender(scene, cam_obj, K, poses, video_resolution=video_res)

        pose_src_label = "refined (relax)" if source_poses == bpy.path.abspath(props.relaxed_poses_file) else "pose estimation (calib)"
        self.report(
            {'INFO'},
            f"{len(poses)} frames mapped to '{cam_obj.name}' ({scene.render.resolution_x}x{scene.render.resolution_y}) using {pose_src_label}.",
        )
        return {'FINISHED'}


class MM_OT_Modeling(Operator):
    bl_idname = "mm.modeling"
    bl_label = "Modeling"
    bl_description = "Run defpcl, debug, and pclcalib to create a 3D triangle mesh in the scene"

    @classmethod
    def poll(cls, context):
        return not context.scene.mm_settings.is_processing

    def execute(self, context):
        scene = context.scene
        props = scene.mm_settings

        defpcl_bin = get_matchmove_bin_path("defpcl")
        debug_bin = get_matchmove_bin_path("debug")
        pclcalib_bin = get_matchmove_bin_path("pclcalib")

        for name, path in (("defpcl", defpcl_bin), ("debug", debug_bin), ("pclcalib", pclcalib_bin)):
            if not os.path.isfile(path):
                self.report({'ERROR'}, f"'{name}' binary not found: {path}")
                return {'CANCELLED'}
            if not os.access(path, os.X_OK):
                self.report({'ERROR'}, f"'{name}' binary lacks execute permission: {path}")
                return {'CANCELLED'}

        video_path = bpy.path.abspath(props.processed_video_file) if props.processed_video_file else ""
        if not video_path and props.video_file:
            video_path = bpy.path.abspath(props.video_file)
        if not video_path or not os.path.isfile(video_path):
            self.report({'ERROR'}, "Tracked video file (V) not found.")
            return {'CANCELLED'}

        cameras_path = resolve_active_poses_file(props)
        if not cameras_path:
            self.report({'ERROR'}, "Camera poses file (C) not found. Run Pose Estimation (calib) first.")
            return {'CANCELLED'}

        intrinsics_path = bpy.path.abspath(props.intrinsics_file)
        if not os.path.isfile(intrinsics_path):
            self.report({'ERROR'}, "Intrinsics file (I) not found.")
            return {'CANCELLED'}

        p_file = resolve_writable_output_path(
            os.path.join(os.path.dirname(os.path.abspath(cameras_path)), "defpcl_P.txt"),
            "defpcl_P.txt",
        )
        w_file = resolve_writable_output_path(
            os.path.join(os.path.dirname(os.path.abspath(cameras_path)), "pclcalib_W.txt"),
            "pclcalib_W.txt",
        )

        try:
            with open(p_file, "w", encoding="utf-8") as f_p:
                res1 = subprocess.run(
                    [defpcl_bin, video_path, "3", cameras_path, "1"],
                    stdout=f_p,
                    stderr=subprocess.PIPE,
                    text=True,
                )
            if res1.returncode != 0:
                err = (res1.stderr or "").strip() or f"code {res1.returncode}"
                self.report({'ERROR'}, f"defpcl error: {err}")
                return {'CANCELLED'}

            with open(p_file, "r", encoding="utf-8") as f_p:
                res_dbg = subprocess.run(
                    [debug_bin, intrinsics_path, cameras_path, video_path],
                    stdin=f_p,
                    stderr=subprocess.PIPE,
                    text=True,
                )
            if res_dbg.returncode != 0:
                err = (res_dbg.stderr or "").strip() or f"code {res_dbg.returncode}"
                self.report({'ERROR'}, f"debug error: {err}")
                return {'CANCELLED'}

            with open(p_file, "r", encoding="utf-8") as f_p, open(w_file, "w", encoding="utf-8") as f_w:
                res2 = subprocess.run(
                    [pclcalib_bin, intrinsics_path, cameras_path],
                    stdin=f_p,
                    stdout=f_w,
                    stderr=subprocess.PIPE,
                    text=True,
                )
            if res2.returncode != 0:
                err = (res2.stderr or "").strip() or f"code {res2.returncode}"
                self.report({'ERROR'}, f"pclcalib error: {err}")
                return {'CANCELLED'}

            coords = []
            with open(w_file, "r", encoding="utf-8") as f_w:
                for line in f_w:
                    stripped = line.strip()
                    if stripped:
                        coords.append(float(stripped.replace(",", ".")))
                        if len(coords) == 9:
                            break

            if len(coords) != 9:
                self.report({'ERROR'}, f"Expected 9 coordinates in W, got {len(coords)}.")
                return {'CANCELLED'}

            verts = [
                (coords[0], coords[2], -coords[1]),
                (coords[3], coords[5], -coords[4]),
                (coords[6], coords[8], -coords[7]),
            ]
            faces = [(0, 1, 2)]

            mesh = bpy.data.meshes.new("MatchmoveTriangleMesh")
            mesh.from_pydata(verts, [], faces)
            mesh.update()

            obj = bpy.data.objects.new("MatchmoveTriangle", mesh)
            scene.collection.objects.link(obj)

            props.status_message = "Modeling finished: triangle created."
            self.report({'INFO'}, "Triangle created in scene from pclcalib output.")
            return {'FINISHED'}

        except Exception as exc:
            msg = f"Modeling error: {exc}"
            props.status_message = msg
            self.report({'ERROR'}, msg)
            return {'CANCELLED'}


class MM_PT_Panel(Panel):
    bl_label = "Matchmove Pipeline"
    bl_idname = "MM_PT_panel"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'Matchmove'

    def draw(self, context):
        layout = self.layout
        props = context.scene.mm_settings

        box_cal = layout.box()
        box_cal.label(text="1. ChArUco / Zhang Calibration", icon='CAMERA_DATA')
        box_cal.prop(props, "convert_to_720p")
        box_cal.operator("mm.show_charuco", icon='WINDOW')
        box_cal.operator("mm.select_and_calibrate", icon='FILE_IMAGE')

        box_mm = layout.box()
        box_mm.label(text="2. Matchmove & Camera", icon='OUTLINER_OB_CAMERA')

        sub_track = box_mm.box()
        sub_track.label(text="track (A B C > F)", icon='TRACKING')
        sub_track.prop(props, "track_num_points")
        sub_track.prop(props, "track_min_distance")
        sub_track.operator("mm.select_and_track", icon='TRACKING')

        box_mm.operator("mm.pose_estimation", icon='ORIENTATION_GIMBAL')
        box_mm.operator("mm.relax", icon='MOD_SMOOTH')
        box_mm.prop(props, "use_refined_poses")

        status_box = box_mm.box()
        status_icon = 'TIME' if props.is_processing else 'INFO'
        status_box.label(text=props.status_message, icon=status_icon)

        box_mm.operator("mm.map_camera", icon='CON_CAMERASOLVER')
        box_mm.operator("mm.modeling", icon='MESH_DATA')


class MM_PT_AdvancedFilesPanel(Panel):
    bl_label = "Advanced Files"
    bl_idname = "MM_PT_advanced_files"
    bl_parent_id = "MM_PT_panel"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'Matchmove'
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        layout = self.layout
        props = context.scene.mm_settings

        box_cfg = layout.box()
        box_cfg.prop(props, "intrinsics_file")
        box_cfg.prop(props, "tracks_file")
        box_cfg.prop(props, "poses_file")
        box_cfg.prop(props, "relaxed_poses_file")


classes = (
    MM_SelectedImage,
    MM_Settings,
    MM_OT_ShowCharuco,
    MM_OT_SelectAndCalibrate,
    MM_OT_SelectAndTrack,
    MM_OT_PoseEstimation,
    MM_OT_Relax,
    MM_OT_MapCamera,
    MM_OT_Modeling,
    MM_PT_Panel,
    MM_PT_AdvancedFilesPanel,
)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.types.Scene.mm_settings = bpy.props.PointerProperty(type=MM_Settings)
    ensure_all_matchmove_binaries_executable()


def unregister():
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
    del bpy.types.Scene.mm_settings


if __name__ == "__main__":
    register()
