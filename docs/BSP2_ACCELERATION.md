# BSP2 OpenCL execution

The collision builder requires **PyOpenCL** and an OpenCL GPU/accelerator with
FP64 support. There is no Python CPU classifier and no CPU fallback.

One OpenCL kernel launch handles every candidate plane for a BSP node. It
computes the score counts and stores each candidate's per-triangle
classifications in a reusable device buffer. Once Python selects the best
candidate from the small count table, the converter retrieves that candidate's
classification row and compacts the front/back/on index lists with NumPy. The
selected triangle classifications are not recomputed and no second kernel is
launched for the split.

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

Each conversion audit report records the selected OpenCL device, candidate
kernel calls, selected split-result reads, triangle upload time, candidate
kernel time, and split-result retrieval time under `bsp2_acceleration`.
The converter also prints timings for source extraction, synthetic packaging,
engine indexing/conversion, output reshaping, Havok decoding, BSP2 building,
and validation.
