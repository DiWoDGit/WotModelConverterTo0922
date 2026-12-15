# -*- coding: utf-8 -*-
"""Required FP64 OpenCL backend for BSP2 candidate classification.

There is deliberately no Python/CPU classification implementation. Missing
PyOpenCL, a compatible OpenCL GPU/accelerator, or a kernel execution error
stops conversion with an explicit error.
"""
from __future__ import annotations

import os
from time import perf_counter

_KERNEL_SOURCE = r"""
#if defined(cl_khr_fp64)
#pragma OPENCL EXTENSION cl_khr_fp64 : enable
#elif defined(cl_amd_fp64)
#pragma OPENCL EXTENSION cl_amd_fp64 : enable
#endif
#pragma OPENCL EXTENSION cl_khr_global_int32_base_atomics : enable
#pragma OPENCL FP_CONTRACT OFF

inline uint classify_triangle(
    __global const double *triangle,
    __global const double *plane,
    const double tolerance)
{
    int has_front = 0;
    int has_back = 0;
    for (uint vertex = 0; vertex < 3; ++vertex) {
        const size_t offset = (size_t)vertex * 3;
        double dot = 0.0;
        dot = dot + plane[0] * triangle[offset];
        dot = dot + plane[1] * triangle[offset + 1];
        dot = dot + plane[2] * triangle[offset + 2];
        const double distance = dot - plane[3];
        if (distance > tolerance) {
            has_front = 1;
        } else if (distance < -tolerance) {
            has_back = 1;
        }
    }
    if (has_front && has_back) return 3; // crossing: both children
    if (has_front) return 0;             // front only
    if (has_back) return 1;              // back only
    return 2;                            // on plane
}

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
    const __global double *triangle =
        triangles + ((size_t)triangle_index * 9);
    const __global double *plane = planes + (candidate_index * 4);
    const uint classification = classify_triangle(triangle, plane, tolerance);
    const size_t base = candidate_index * 4;

    if (classification == 0) {
        atomic_inc((volatile __global uint *)(counts + base));
    } else if (classification == 1) {
        atomic_inc((volatile __global uint *)(counts + base + 1));
    } else if (classification == 2) {
        atomic_inc((volatile __global uint *)(counts + base + 2));
    } else {
        atomic_inc((volatile __global uint *)(counts + base));
        atomic_inc((volatile __global uint *)(counts + base + 1));
        atomic_inc((volatile __global uint *)(counts + base + 3));
    }
}

__kernel void split_selected_plane(
    __global const double *triangles,
    __global const double *plane,
    __global const uint *indices,
    const uint index_count,
    const double tolerance,
    __global uint *classifications)
{
    const size_t local_triangle_index = get_global_id(0);
    if (local_triangle_index >= index_count) return;

    const uint triangle_index = indices[local_triangle_index];
    const __global double *triangle =
        triangles + ((size_t)triangle_index * 9);
    classifications[local_triangle_index] =
        classify_triangle(triangle, plane, tolerance);
}
"""

_RUNTIME = None
_LAST_BACKEND_INFO = {
    "backend": "not-required",
    "device": "",
    "opencl_nodes": 0,
    "opencl_split_nodes": 0,
    "triangle_upload_seconds": 0.0,
    "candidate_classification_seconds": 0.0,
    "selected_split_seconds": 0.0,
}


def _get_runtime():
    """Load an OpenCL GPU/accelerator with FP64 and compile both kernels."""
    global _RUNTIME
    if _RUNTIME is not None:
        return _RUNTIME

    try:
        import numpy as np
        import pyopencl as cl
    except Exception as exc:
        raise RuntimeError(
            "BSP2 conversion requires PyOpenCL. Install the project "
            "requirements and an OpenCL GPU driver."
        ) from exc

    try:
        devices = []
        for platform in cl.get_platforms():
            for device in platform.get_devices():
                is_compute_device = bool(
                    device.type & (
                        cl.device_type.GPU | cl.device_type.ACCELERATOR
                    )
                )
                extensions = set(str(device.extensions).split())
                has_fp64 = bool(
                    {"cl_khr_fp64", "cl_amd_fp64"} & extensions
                )
                has_global_atomics = "cl_khr_global_int32_base_atomics" in extensions
                if is_compute_device and has_fp64 and has_global_atomics:
                    devices.append((platform, device))
    except Exception as exc:
        raise RuntimeError("OpenCL GPU/accelerator discovery failed") from exc

    if not devices:
        raise RuntimeError(
            "BSP2 conversion requires an OpenCL GPU/accelerator with FP64 "
            "(cl_khr_fp64 or cl_amd_fp64) and 32-bit global atomics; "
            "no compatible device was found."
        )

    errors = []
    for platform, device in devices:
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

    raise RuntimeError(
        "Could not compile the FP64 BSP2 OpenCL kernels on any compatible "
        "device: %s" % "; ".join(errors)
    )


class OpenCLTriangleClassifier:
    """Classify BSP2 candidates and the selected split on the OpenCL device."""

    def __init__(self, runtime, triangles):
        self.runtime = runtime
        np = runtime["np"]
        cl = runtime["cl"]
        triangle_data = np.ascontiguousarray(
            triangles, dtype=np.float64
        ).reshape(-1)
        self.triangle_count = len(triangles)
        if self.triangle_count > 0xFFFFFFFF:
            raise OverflowError("BSP2 mesh exceeds the OpenCL uint32 index range")
        upload_started = perf_counter()
        self.triangle_buffer = cl.Buffer(
            runtime["context"],
            cl.mem_flags.READ_ONLY | cl.mem_flags.COPY_HOST_PTR,
            hostbuf=triangle_data,
        )
        _LAST_BACKEND_INFO["triangle_upload_seconds"] += (
            perf_counter() - upload_started
        )

    def classify(self, indices, planes, tolerance):
        """Return (front, back, on, crossing) counts for every candidate."""
        if not indices or not planes:
            raise ValueError("OpenCL BSP2 classification requires indices and planes")
        if len(indices) > 0xFFFFFFFF or len(planes) > 0xFFFFFFFF:
            raise OverflowError("BSP2 node exceeds the OpenCL uint32 range")

        runtime = self.runtime
        np = runtime["np"]
        cl = runtime["cl"]
        operation_started = perf_counter()
        try:
            plane_data = np.ascontiguousarray(planes, dtype=np.float64).reshape(-1)
            index_data = np.ascontiguousarray(indices, dtype=np.uint32)
            counts = np.zeros((len(planes), 4), dtype=np.uint32)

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
            _LAST_BACKEND_INFO["opencl_nodes"] += 1
            _LAST_BACKEND_INFO["candidate_classification_seconds"] += (
                perf_counter() - operation_started
            )
            return [tuple(int(value) for value in row) for row in counts]
        except Exception as exc:
            raise RuntimeError(
                "OpenCL BSP2 candidate classification failed; CPU fallback "
                "is disabled."
            ) from exc

    def split(self, indices, plane, tolerance):
        """Classify the selected plane on OpenCL; materialize its index lists."""
        if not indices:
            raise ValueError("OpenCL BSP2 split requires triangle indices")
        if len(indices) > 0xFFFFFFFF:
            raise OverflowError("BSP2 node exceeds the OpenCL uint32 range")

        runtime = self.runtime
        np = runtime["np"]
        cl = runtime["cl"]
        operation_started = perf_counter()
        try:
            plane_data = np.ascontiguousarray(plane, dtype=np.float64)
            index_data = np.ascontiguousarray(indices, dtype=np.uint32)
            classifications = np.empty(len(indices), dtype=np.uint32)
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
            classifications_buffer = cl.Buffer(
                runtime["context"],
                cl.mem_flags.WRITE_ONLY,
                classifications.nbytes,
            )
            runtime["program"].split_selected_plane(
                runtime["queue"],
                (len(indices),),
                None,
                self.triangle_buffer,
                plane_buffer,
                index_buffer,
                np.uint32(len(indices)),
                np.float64(tolerance),
                classifications_buffer,
            )
            cl.enqueue_copy(
                runtime["queue"],
                classifications,
                classifications_buffer,
                is_blocking=True,
            )

            front = []
            back = []
            on = []
            for triangle_index, classification in zip(indices, classifications):
                if classification == 0:
                    front.append(triangle_index)
                elif classification == 1:
                    back.append(triangle_index)
                elif classification == 2:
                    on.append(triangle_index)
                elif classification == 3:
                    front.append(triangle_index)
                    back.append(triangle_index)
                else:
                    raise RuntimeError(
                        "OpenCL BSP2 kernel returned an invalid classification"
                    )
            _LAST_BACKEND_INFO["opencl_split_nodes"] += 1
            _LAST_BACKEND_INFO["selected_split_seconds"] += (
                perf_counter() - operation_started
            )
            return front, back, on
        except Exception as exc:
            raise RuntimeError(
                "OpenCL BSP2 selected-plane split failed; CPU fallback is disabled."
            ) from exc


def create_classifier(triangles, leaf_size=10):
    """Create the required OpenCL classifier; never return a CPU backend."""
    mode = os.environ.get("WOT_BSP2_BACKEND", "opencl").strip().casefold()
    if mode != "opencl":
        raise RuntimeError(
            "WOT_BSP2_BACKEND must be 'opencl'. CPU backend/fallback is disabled."
        )

    runtime = _get_runtime()
    classifier = OpenCLTriangleClassifier(runtime, triangles)
    _LAST_BACKEND_INFO.update({
        "backend": "opencl",
        "device": runtime["device_name"],
        "opencl_nodes": 0,
        "opencl_split_nodes": 0,
        "triangle_upload_seconds": 0.0,
        "candidate_classification_seconds": 0.0,
        "selected_split_seconds": 0.0,
    })
    return classifier



def mark_no_partition():
    """Record that this mesh is a single leaf and requires no plane kernel."""
    _LAST_BACKEND_INFO.update({
        "backend": "not-required",
        "device": "",
        "opencl_nodes": 0,
        "opencl_split_nodes": 0,
        "triangle_upload_seconds": 0.0,
        "candidate_classification_seconds": 0.0,
        "selected_split_seconds": 0.0,
    })


def get_backend_info():
    """Return a copy of the active OpenCL backend and kernel-call counters."""
    return dict(_LAST_BACKEND_INFO)
