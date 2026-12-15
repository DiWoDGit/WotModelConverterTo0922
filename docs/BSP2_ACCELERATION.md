# BSP2 acceleration

The collision builder scores candidate BSP2 planes without allocating temporary
front/back/on/crossing lists for every candidate. It creates those lists only
for the winning plane.

An optional OpenCL backend can classify large candidate batches on an FP64
device. Havok parsing, mesh decoding, candidate-plane generation, final tree
construction, BSP2 serialization, and validation remain on the CPU.

## Default behavior

The default backend is `auto`. OpenCL is used only when:

- PyOpenCL is installed;
- an OpenCL device supports FP64;
- the mesh is large enough to exceed the configured work threshold; and
- no classification falls inside the floating-point boundary guard.

Small nodes and ambiguous classifications are processed by the CPU. If device
discovery, kernel compilation, memory allocation, or execution fails, the
conversion continues on the CPU.

Install the optional dependency with:

```bash
python -m pip install -r requirements-opencl.txt
```

## Runtime controls

- `WOT_BSP2_BACKEND=auto`: use OpenCL when a compatible device is available
  (default).
- `WOT_BSP2_BACKEND=cpu`: disable OpenCL and use the CPU implementation.
- `WOT_BSP2_BACKEND=opencl`: request OpenCL; CPU fallback remains enabled if
  OpenCL is unavailable or a node is numerically ambiguous.
- `WOT_BSP2_OPENCL_MIN_WORK=32768`: minimum
  `candidate_count * node_triangle_count` before an OpenCL launch.

The selected backend and fallback counts are included in each collision
conversion audit report under `bsp2_acceleration`.

## Correctness

The OpenCL kernel uses double precision and disables floating-point
contraction. Values sufficiently close to the BSP2 plane tolerance are treated
as ambiguous and recomputed on the CPU. Candidate order, scoring tuple,
tie-breaking, final child lists, and serialization are unchanged.
