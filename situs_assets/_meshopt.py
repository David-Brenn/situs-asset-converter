"""Thin, explicitly-typed ctypes binding to the meshoptimizer C library.

The `meshoptimizer` PyPI package ships the compiled library, but some of its
Python wrappers lack ctypes signatures. We load the same library and declare
exactly the functions we use.
"""
from __future__ import annotations

import ctypes

import numpy as np

SIMPLIFY_LOCK_BORDER = 1
SIMPLIFY_SPARSE = 2
SIMPLIFY_ERROR_ABSOLUTE = 4
SIMPLIFY_PRUNE = 8

_lib = None
_u32p = ctypes.POINTER(ctypes.c_uint)
_f32p = ctypes.POINTER(ctypes.c_float)
_u8p = ctypes.POINTER(ctypes.c_ubyte)
_sz = ctypes.c_size_t


def lib():
    global _lib
    if _lib is None:
        from meshoptimizer._loader import find_library
        L = ctypes.CDLL(find_library())
        L.meshopt_simplify.argtypes = [_u32p, _u32p, _sz, _f32p, _sz, _sz, _sz, ctypes.c_float,
                                       ctypes.c_uint, _f32p]
        L.meshopt_simplify.restype = _sz
        L.meshopt_simplifyWithAttributes.argtypes = [_u32p, _u32p, _sz, _f32p, _sz, _sz, _f32p, _sz,
                                                     _f32p, _sz, _u8p, _sz, ctypes.c_float,
                                                     ctypes.c_uint, _f32p]
        L.meshopt_simplifyWithAttributes.restype = _sz
        L.meshopt_optimizeVertexCache.argtypes = [_u32p, _u32p, _sz, _sz]
        L.meshopt_optimizeVertexCache.restype = None
        _lib = L
    return _lib


def _p(a, t):
    return a.ctypes.data_as(t)


def simplify(indices: np.ndarray, positions: np.ndarray, target_index_count: int,
             target_error: float = 1.0, options: int = 0) -> np.ndarray:
    idx = np.ascontiguousarray(indices, np.uint32)
    pos = np.ascontiguousarray(positions, np.float32)
    dest = np.zeros(len(idx), np.uint32)
    err = ctypes.c_float(0)
    n = lib().meshopt_simplify(_p(dest, _u32p), _p(idx, _u32p), len(idx), _p(pos, _f32p), len(pos),
                               12, int(target_index_count), float(target_error), options,
                               ctypes.byref(err))
    return dest[:n].copy()


def simplify_with_attributes(indices, positions, attributes, weights, target_index_count,
                             target_error: float = 1.0, options: int = 0) -> np.ndarray:
    idx = np.ascontiguousarray(indices, np.uint32)
    pos = np.ascontiguousarray(positions, np.float32)
    att = np.ascontiguousarray(attributes, np.float32)
    w = np.ascontiguousarray(weights, np.float32)
    assert att.shape[0] == pos.shape[0] and att.shape[1] == len(w) <= 32
    dest = np.zeros(len(idx), np.uint32)
    err = ctypes.c_float(0)
    n = lib().meshopt_simplifyWithAttributes(
        _p(dest, _u32p), _p(idx, _u32p), len(idx), _p(pos, _f32p), len(pos), 12,
        _p(att, _f32p), att.shape[1] * 4, _p(w, _f32p), len(w), None,
        int(target_index_count), float(target_error), options, ctypes.byref(err))
    return dest[:n].copy()


def optimize_vertex_cache(indices: np.ndarray, vertex_count: int) -> np.ndarray:
    idx = np.ascontiguousarray(indices, np.uint32)
    dest = np.zeros_like(idx)
    lib().meshopt_optimizeVertexCache(_p(dest, _u32p), _p(idx, _u32p), len(idx), int(vertex_count))
    return dest
