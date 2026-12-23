# Matchmove Blender Add-on (`blmatchmove`)

Add-on for **Blender 4.0+** that integrates ChArUco/Zhang calibration, feature tracking (`track`), camera pose estimation (`calib`), pose refinement (`relax`), Blender camera mapping, and initial 3D modeling (`defpcl`, `debug`, `pclcalib`) using the compiled executables inside `blmatchmove/matchmove/bin/`.

This software is based on the matchmove system presented in the book <a href="https://www.routledge.com/Introduction-to-Visual-Effects-A-Computational-Approach/Velho-Velho/p/book/9781032072302">Introduction to Visual Effects: A computational approach</a>, from Bruno Madeira and Luiz Velho. The software of that book (<a href="https://github.com/visgraf/vfx">`visgraf/vfx`</a>) implements the core of the mathematics necessary for building: Matchmove, Path Tracing (Monte Carlo Rendering) and Image Based Lighting. This add-on uses an optimized version of the matchmove software from that package, incorporating parallel processing and automatic differentiation.

## Project & Package Structure

At the repository root, the source tree is organized as follows (running `make install` compiles the modules in `base/` and `proj/`, populates `bin/`, `include/`, and `lib/`, and generates the `blmatchmove/` directory and `blmatchmove.zip` package):

```text
matchmove/
├── Makefile
├── __init__.py
├── base/
├── proj/
├── include/
├── lib/
└── bin/
    ├── charuco_display
    ├── charuco_calibrate
    ├── track
    ├── calib
    ├── relax
    ├── defpcl
    ├── debug
    └── pclcalib
```

## Installation on Linux / Ubuntu (From Source)

### 1. Install System Dependencies

Before compiling the C/C++ modules and packaging the add-on, install the required build tools and libraries on Ubuntu/Debian:

```bash
sudo apt update && sudo apt install -y \
cmake \
build-essential \
bison \
flex \
ffmpeg \
imagemagick \
libopencv-dev \
libomp-dev \
libgsl-dev \
libpng-dev \
libceres-dev \
zip \
unzip
```

### 2. Clone, Compile, and Package `blmatchmove.zip`

```bash
git clone https://github.com/brmadeira/blmatchmove.git
cd blmatchmove
make install
```

The `install` target runs `make install` in `base/` and `proj/`, copies `bin/` to `blmatchmove/matchmove/bin`, copies `__init__.py` to `blmatchmove/`, and creates `blmatchmove.zip`.

*(Note: When enabled in Blender, the add-on automatically applies user execute permissions `+x` to all binaries in `matchmove/bin/` during registration. Manual `chmod +x` is only needed if filesystem ownership or mount options prevent automatic permission changes.)*

### 3. Install and Enable in Blender

1. Open **Blender (4.0+)** on Ubuntu.
2. Go to **Edit > Preferences > Add-ons > Install...**, select `blmatchmove.zip`, keep the filter set to **All**, and enable **BlMatchmove**.
3. In the **View3D**, press `N` to open the sidebar and select the **Matchmove** tab.
4. **Save your `.blend` file** into a writable directory before running the pipeline so relative paths (`//intrinsics.txt`, `//features.txt`, `//extrinsics.txt`, `//extrinsics_relaxed.txt`) resolve cleanly to your project folder.

## Usage

## Menu

Open the **Matchmove Pipeline** panel in the **View3D** sidebar (`N`).

![Menu Display](manual_files/menu.png)

In order to perform the matchmove process, the buttons of this menu must be used from the top to botton.

### 1. ChArUco / Zhang Calibration

1. Configure **Convert Videos to 720p** (when enabled, videos are converted to 720p prior to frame sampling and tracking, using OpenCV with `ffmpeg` as fallback. We recommend to use this option.).
2. Click **Show ChArUco Pattern** to present a charuco pattern over the screen. Make a small video clip (about 10 seconds) of the pattern, moving the camera from different angles, presenting the pattern from many perspectives. Another option consists in collecting a set of different images from many perspectives, but we believe that the video approach is more practical.
<a href="https://youtu.be/ghyol29TsyU">▶️ Zhag's calibration video example</a>
4. Click **Calibrate**, select ChArUco pattern images or a calibration video (`.mp4`, `.avi`, `.mov`, etc.) created in the previous step.
5. Monitor the **Status** field (`Zhang: processing...` until `Zhang ok...`). The resulting camera intrinsic matrix is saved to `intrinsics.txt`.

### 2. Feature Tracking (`track`)

1. Create a small video moving the same camera from about 10 seconds. You must keep in mind that the information comes from the movement, so you have to make a clip with movement. The camera must be using the same configurations used in the previous calibration step.<a href="https://youtu.be/4Z8oRZkpVs8">▶️ Input video</a>
2. Adjust **Num. Points** and **Min. Distance**. We recomend to use the default configurations as the first try.
3. Click **Tracking (track)** and choose your target video which you want to add the virtual object.
4. The add-on writes tracked features to `features.txt`, assigns the processed video as the active camera background image, and reports the saved file size in **Status**.

### 3. Pose Estimation (`calib`) & Refinement (`relax`)

1. Click **Pose Estimation (calib)** to compute extrinsic camera poses in the background (`extrinsics.txt`). It is a probabilistic procedure, and can demand from seconds to minutes for processing a small video. If this process fails repeat the tracking procedure with more tracked points.
2. Optionally, click **Relax (relax)** to smooth/refine the estimated poses (`extrinsics_relaxed.txt`). Do it only if the precision of the previous calibration procedure was not good enougth. In other words, do not use it in your first try.
3. Toggle **Use Refined Poses (Relax)** to switch between refined poses and raw `calib` poses when both files are available. Use this option only if you have pressed the relax button before.

### 4. Camera Mapping & 3D Modeling

1. Click **Map Camera in Blender** to apply intrinsics, camera poses (converting coordinates between Matchmove and Blender conventions), render resolution, and background video to the active camera.
2. Click **Modeling** to run the modeling tool that allows you to insert triangles into the scene.
3. Use the slider in the bottom of the modeling tool to select one frame of the video.
4. Localize 3 notable points that will be the vertices of the triangle. Typically this triangle will be used as the support surface of the inserted 3D object.
5. Click the right button to mark three points: 1, 2 and 3 representing the vertices of the triangle in that frame. After that, press the space button, which will save the points and make the points disappear.
6. Change the slider to another frame and repeat the previous procedure selecting the same set of 3 points in the same order and pressing the space bar after that.
<p align="center">
  <img src="manual_files/triangle.jpg" width="600">
  <img src="manual_files/triangle2.jpg" width="600">
</p>
7. Repeat 5 and 6 at least 2 times and press ESC. After that, the tool will present a small video clip with the triangle over it. And a triangle will be created in the 3D scene of the Blender's modeling tool.
8. If the quality of the superposition of the triangle is not good enougth, repeat the tracking with more tracked points, repeat the pose estimation, repeat the mapping of cameras, and use the modeling tool again until achieve a good result. You must keep in mind that some scenes can be very poor, making it impossible to track good points.   

### 5. Insert a 3D object over the triangle and creating Visual Effects

After inserting a triangle in the scene that corresponds to the support of the 3D object, you can put an object over it. Optionally you can erase the surface after inserting the object, or you can use it in an Image Based Lighting process to catch the shadow of the object. If you want to do it we recomend you to study the Blender's documentation. 

If you change Blender to the view's camera you will see the 3D model superimposed to a frame of the video. You can use the timeline of Blender to check all frames.
Note that the calibration process do not estimate the last cameras of the video. As a consequence you must cut the end of the animation.
<p align="center">
  <img src="manual_files/monkey.jpg">
</p>


### 5. Example of Result
<a href="https://youtu.be/0UXrBU8lPl4">▶️ Video Result</a>



### Advanced Files

The tool also has an **Advanced Files** files button inside the **Matchmove** panel to inspect or customize the paths for `intrinsics_file`, `tracks_file`, `poses_file`, and `relaxed_poses_file`. It can be used if you want to inspect the parameters created in each step, or if you want to change the directory to save the intermediate files.
