# BSP2 OpenCL execution

The collision builder requires **PyOpenCL** and an OpenCL GPU/accelerator with
FP64 support. There is no Python CPU classifier and no CPU fallback.

PyOpenCL runs both compute-heavy BSP2 operations on the device:

- classify every triangle against each candidate plane and compute the BSP
  score counts;
- classify triangles against the selected plane before distributing triangle
  references to the front, back, and on-plane lists.

The CPU still performs Havok parsing, compressed-mesh decoding, candidate
plane generation, BSP recursion, score selection, serialization, and
validation. Those steps are not OpenCL kernels. Triangle classification for
candidate scoring and for the selected split runs on the OpenCL device.

## Installation

Install the regular project requirements:

```bash
python -m pip install -r requirements.txt
```

Also install an OpenCL runtime/driver supplied by the GPU vendor. PyOpenCL is
only the Python binding; it does not install the device driver.

The converter requires a device that advertises `cl_khr_fp64` or
`cl_amd_fp64`. GPU or accelerator devices are accepted; CPU OpenCL devices are
not selected.

## Runtime

The backend is mandatory for every BSP2 tree that needs a partition. Setting
`WOT_BSP2_BACKEND` to anything other than `opencl` is an error.

If PyOpenCL, the OpenCL platform/driver, an FP64-capable device, kernel
compilation, memory allocation, or kernel execution is unavailable or fails,
the conversion stops with an explicit error. It never silently switches to
Python CPU classification.

A mesh that fits in one BSP2 leaf does not need plane classification and
therefore does not launch a kernel.

Each conversion audit report records the selected OpenCL device, the number
of candidate-classification kernel calls, and the number of selected-plane
split kernel calls under `bsp2_acceleration`.
