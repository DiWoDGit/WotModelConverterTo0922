# -*- coding: utf-8 -*-
"""Optional FP64 OpenCL acceleration for BSP2 candidate classification.

PyOpenCL is deliberately optional. The collision builder keeps its CPU path
when no compatible OpenCL runtime/device is installed or when a node is too
small to amortize device launch and transfer overhead.
"""
from __future__ import annotations

import os


_KERNEL_SOURCE = r"""
#if defined(cl_khr_fp64)
#pragma OPENCL EXTENSION cl_khr_fp64 : enable
#elif defined(cl_amd_fp64)
#pragma OPENCL EXTENSION cl_amd_fp64 : enable
#endif
#pragma OPENCL FP_CONTRACT OFF

__kernel void classify_candidates(
    __global const double *triangles,
    __global const double *planes,
    __global const uint *indices,
    const uint index_count,
    const uint candidate_count,
    const double tolerance,
    __global uint *counts)
{
    const size_t candidate_index = get_global_id(0);
    const size_t local_triangle_index = get_global_id(1);
    if (candidate_index >= candidate_count ||
        local_triangle_index >= index_count) {
        return;
    }

    const uint triangle_index = indices[local_triangle_index];
    const __global double *triangle = triangles + ((size_t)triangle_index * 9);
    const __global double *plane = planes + (candidate_index * 4);

    int has_front = 0;
    int has_back = 0;
    int ambiguous = 0;

    for (uint vertex = 0; vertex < 3; ++vertex) {
        const size_t offset = (size_t)vertex * 3;
        double dot = 0.0;
        dot = dot + plane[0] * triangle[offset];
        dot = dot + plane[1] * triangle[offset + 1];
        dot = dot + plane[2] * triangle[offset + 2];
        const double distance = dot - plane[3];

        // Near-boundary values are recomputed by Python using its exact CPU
        // arithmetic before a candidate can influence the selected tree.
        const double guard = 1.0e-12 * (1.0 + fabs(dot) + fabs(plane[3]));
        if (fabs(fabs(distance) - tolerance) <= guard) {
            ambiguous = 1;
        }
        if (distance > tolerance) {
            has_front = 1;
        } else if (distance < -tolerance) {
            has_back = 1;
        }
    }

    const size_t base = candidate_index * 5;
    if (has_front && has_back) {
        atomic_inc((volatile __global uint *)(counts + base));
        atomic_inc((volatile __global uint *)(counts + base + 1));
        atomic_inc((volatile __global uint *)(counts + base + 3));
    } else if (has_front) {
        atomic_inc((volatile __global uint *)(counts + base));
    } else if (has_back) {
        atomic_inc((volatile __global uint *)(counts + base + 1));
    } else {
        atomic_inc((volatile __global uint *)(counts + base + 2));
    }
    if (ambiguous) {
        atomic_inc((volatile __global uint *)(counts + base + 4));
    }
}
"""

_RUNTIME = None
_RUNTIME_ATTEMPTED = False
_RUNTIME_ERROR = ""
_LAST_BACKEND_INFO = {
    "backend": "cpu",
    "device": "",
    "opencl_nodes": 0,
    "cpu_fallback_nodes": 0,
    "reason": "OpenCL classifier has not been requested",
}


def _set_reason(reason):
    _LAST_BACKEND_INFO["reason"] = str(reason)


def _get_runtime():
    """Create and cache the first usable FP64 OpenCL runtime in this process."""
    global _RUNTIME, _RUNTIME_ATTEMPTED, _RUNTIME_ERROR
    if _RUNTIME_ATTEMPTED:
        return _RUNTIME
    _RUNTIME_ATTEMPTED = True

    try:
        import numpy as np
        import pyopencl as cl
    except Exception as exc:
        _RUNTIME_ERROR = "PyOpenCL unavailable: %s" % exc
        return None

    try:
        devices = []
        for platform in cl.get_platforms():
            try:
                platform_devices = platform.get_devices()
            except Exception:
                continue
            for device in platform_devices:
                extensions = set(str(device.extensions).split())
                if not ({"cl_khr_fp64", "cl_amd_fp64"} & extensions):
                    continue
                if device.type & cl.device_type.GPU:
                    priority = 0
                elif device.type & cl.device_type.ACCELERATOR:
                    priority = 1
                else:
                    priority = 2
                devices.append((priority, platform, device))
        devices.sort(key=lambda item: item[0])
    except Exception as exc:
        _RUNTIME_ERROR = "OpenCL discovery failed: %s" % exc
        return None

    if not devices:
        _RUNTIME_ERROR = "No OpenCL device with FP64 support was found"
        return None

    errors = []
    for _priority, platform, device in devices:
        try:
            context = cl.Context(devices=[device])
            queue = cl.CommandQueue(context, device=device)
            program = cl.Program(context, _KERNEL_SOURCE).build(
                options=["-cl-std=CL1.2"]
            )
            _RUNTIME = {
                "np": np,
                "cl": cl,
                "context": context,
                "queue": queue,
                "program": program,
                "device_name": str(device.name).strip(),
                "platform_name": str(platform.name).strip(),
            }
            return _RUNTIME
        except Exception as exc:
            errors.append("%s: %s" % (getattr(device, "name", "device"), exc))

    _RUNTIME_ERROR = "No FP64 OpenCL device could build the BSP2 kernel: %s" % (
        "; ".join(errors)
    )
    return None


def _minimum_work():
    try:
        return max(1, int(os.environ.get("WOT_BSP2_OPENCL_MIN_WORK", "32768")))
    except (TypeError, ValueError):
        return 32768


class _OpenCLTriangleClassifier:
    def __init__(self, runtime, triangles):
        self.runtime = runtime
        np = runtime["np"]
        cl = runtime["cl"]
        triangle_data = np.ascontiguousarray(
            triangles, dtype=np.float64
        ).reshape(-1)
        self.triangle_count = len(triangles)
        self.triangle_buffer = cl.Buffer(
            runtime["context"],
            cl.mem_flags.READ_ONLY | cl.mem_flags.COPY_HOST_PTR,
            hostbuf=triangle_data,
        )
        self.minimum_work = _minimum_work()

    def classify(self, indices, planes, tolerance):
        """Return (front, back, on, crossing) counts or None for CPU fallback."""
        work = len(indices) * len(planes)
        if work < self.minimum_work:
            return None
        if not indices or not planes:
            return None
        if self.triangle_count > 0xFFFFFFFF or len(indices) > 0xFFFFFFFF:
            _LAST_BACKEND_INFO["cpu_fallback_nodes"] += 1
            _set_reason("BSP2 index range exceeds the OpenCL kernel's uint32 limit")
            return None

        runtime = self.runtime
        np = runtime["np"]
        cl = runtime["cl"]
        try:
            plane_data = np.ascontiguousarray(planes, dtype=np.float64).reshape(-1)
            index_data = np.ascontiguousarray(indices, dtype=np.uint32)
            counts = np.zeros((len(planes), 5), dtype=np.uint32)

            plane_buffer = cl.Buffer(
                runtime["context"],
                cl.mem_flags.READ_ONLY | cl.mem_flags.COPY_HOST_PTR,
                hostbuf=plane_data,
            )
            index_buffer = cl.Buffer(
                runtime["context"],
                cl.mem_flags.READ_ONLY | cl.mem_flags.COPY_HOST_PTR,
                hostbuf=index_data,
            )
            counts_buffer = cl.Buffer(
                runtime["context"],
                cl.mem_flags.READ_WRITE | cl.mem_flags.COPY_HOST_PTR,
                hostbuf=counts,
            )

            runtime["program"].classify_candidates(
                runtime["queue"],
                (len(planes), len(indices)),
                None,
                self.triangle_buffer,
                plane_buffer,
                index_buffer,
                np.uint32(len(indices)),
                np.uint32(len(planes)),
                np.float64(tolerance),
                counts_buffer,
            )
            cl.enqueue_copy(
                runtime["queue"], counts, counts_buffer, is_blocking=True
            )

            if np.any(counts[:, 4]):
                _LAST_BACKEND_INFO["cpu_fallback_nodes"] += 1
                _set_reason(
                    "FP64 result within the boundary guard; node recomputed on CPU"
                )
                return None

            _LAST_BACKEND_INFO["backend"] = "opencl"
            _LAST_BACKEND_INFO["opencl_nodes"] += 1
            _LAST_BACKEND_INFO["device"] = runtime["device_name"]
            _set_reason("FP64 OpenCL candidate classification")
            return [
                tuple(int(value) for value in row[:4])
                for row in counts
            ]
        except Exception as exc:
            _LAST_BACKEND_INFO["cpu_fallback_nodes"] += 1
            _set_reason("OpenCL classification failed; CPU fallback: %s" % exc)
            return None


def create_classifier(triangles, leaf_size=10):
    """Return a per-mesh OpenCL classifier, or None for the CPU path."""
    global _LAST_BACKEND_INFO
    _LAST_BACKEND_INFO = {
        "backend": "cpu",
        "device": "",
        "opencl_nodes": 0,
        "cpu_fallback_nodes": 0,
        "reason": "",
    }

    mode = os.environ.get("WOT_BSP2_BACKEND", "auto").strip().casefold()
    if mode in {"cpu", "off", "0", "false", "no"}:
        _set_reason("OpenCL disabled by WOT_BSP2_BACKEND")
        return None
    if mode not in {"auto", "opencl", "on", "1", "true", "yes"}:
        _set_reason("Unknown WOT_BSP2_BACKEND value; using CPU")
        return None

    candidate_count = min(24, len(triangles))
    if len(triangles) <= leaf_size or candidate_count * len(triangles) < _minimum_work():
        _set_reason("Mesh is below the OpenCL work threshold")
        return None

    runtime = _get_runtime()
    if runtime is None:
        _set_reason(_RUNTIME_ERROR or "OpenCL runtime unavailable; using CPU")
        return None

    try:
        classifier = _OpenCLTriangleClassifier(runtime, triangles)
    except Exception as exc:
        _set_reason("OpenCL triangle upload failed; using CPU: %s" % exc)
        return None

    _LAST_BACKEND_INFO["device"] = runtime["device_name"]
    _set_reason("FP64 OpenCL ready; CPU handles small BSP2 nodes")
    return classifier


def get_backend_info():
    """Return a copy of the backend status for conversion audit reports."""
    return dict(_LAST_BACKEND_INFO)
