"""Blackboard frame fusion and illumination-invariant chalk-grid descriptors.

Given a list of grayscale video frames, produces a single fused
grayscale image that suppresses teacher occlusion, camera PTZ drift
ghosting, and transient eraser lines while preserving persistent chalk,
along with local 4x3 chalk-stroke orientation grid descriptors for
lighting-invariant and partial-erasure-tolerant graphical board matching.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Protocol

import numpy as np
from PIL import Image

logger = logging.getLogger("lecture_agent.plugin.vlm.fusion")

GRID_ROWS = 3
GRID_COLS = 4
ORIENTATION_BINS = 8


class VideoFrame(Protocol):
    @property
    def data(self) -> np.ndarray: ...


def fuse_frames(
    frames: Sequence[VideoFrame],
    *,
    crop: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0),
    max_width: int = 0,
    align: bool = True,
    min_persistence: int | None = None,
) -> np.ndarray:
    """Fuse a window of grayscale video frames into one clean blackboard image."""
    fused, _ = _fuse_impl(
        frames,
        crop=crop,
        max_width=max_width,
        align=align,
        min_persistence=min_persistence,
    )
    return fused


def fuse_frames_with_features(
    frames: Sequence[VideoFrame],
    *,
    crop: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0),
    max_width: int = 0,
    align: bool = True,
    min_persistence: int | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Fuse frames and return ``(fused_uint8, chalk_grid_features)``."""
    fused, mask = _fuse_impl(
        frames,
        crop=crop,
        max_width=max_width,
        align=align,
        min_persistence=min_persistence,
    )
    return fused, extract_chalk_grid_features(mask, is_binary_mask=True)


def _fuse_impl(
    frames: Sequence[VideoFrame],
    *,
    crop: tuple[float, float, float, float],
    max_width: int,
    align: bool,
    min_persistence: int | None,
) -> tuple[np.ndarray, np.ndarray]:
    if len(frames) < 3:
        raise ValueError("at least 3 frames are required for fusion")

    board_frames = np.stack(
        [_resize_width(_apply_crop(f.data, crop), max_width) for f in frames], axis=0
    )

    if align:
        board_frames = _fft_align(board_frames)

    count, height, width = board_frames.shape
    fused = np.empty((height, width), dtype=np.uint8)
    valid_chalk = np.empty((height, width), dtype=bool)
    persistence = min_persistence if min_persistence is not None else 5
    # Bound temporal scratch arrays independently of the image resolution.
    tile_rows = max(1, 262144 // (count * width))
    rank = 0.3 * (count - 1)
    lower = int(rank)
    fraction = rank - lower
    for y0 in range(0, height, tile_rows):
        y1 = min(height, y0 + tile_rows)
        tile = np.array(
            np.moveaxis(board_frames[:, y0:y1, :], 0, -1),
            dtype=np.float32,
            order="C",
        )
        # Contiguous short sorts avoid percentile's strided multi-index partition.
        ordered = np.sort(tile, axis=-1)
        low = ordered[..., lower]
        high = ordered[..., lower + 1]
        if fraction >= 0.5:
            bg = high - (high - low) * (1.0 - fraction)
        else:
            bg = low + (high - low) * fraction
        del ordered, low, high

        # The first difference repeats once before the five-frame edge padding.
        diff = np.abs(np.diff(tile, axis=-1))
        padded = np.pad(diff, ((0, 0), (0, 0), (3, 2)), mode="edge")
        activity = (
            padded[..., :-4]
            + padded[..., 1:-3]
            + padded[..., 2:-2]
            + padded[..., 3:-1]
            + padded[..., 4:]
        ) / 5.0
        is_chalk = activity < 12.0
        del diff, padded

        # Reuse the activity buffer for vertical and horizontal gradients.
        np.subtract(tile[1:], tile[:-1], out=activity[1:])
        if y0:
            np.subtract(tile[0], board_frames[:, y0 - 1, :].T, out=activity[0])
        else:
            activity[0] = 0
        np.abs(activity, out=activity)
        grad_x = np.empty_like(tile)
        np.subtract(tile[:, 1:], tile[:, :-1], out=grad_x[:, 1:])
        grad_x[:, 0] = 0
        np.abs(grad_x, out=grad_x)
        activity += grad_x
        is_chalk &= activity > 14.0
        is_chalk &= tile - bg[..., None] > 22.0

        counts = np.sum(is_chalk, axis=-1)
        valid = (
            (counts >= persistence)
            | (is_chalk[..., -1] & is_chalk[..., -2] & is_chalk[..., -3])
            | (is_chalk[..., 0] & is_chalk[..., 1] & is_chalk[..., 2])
        )
        valid_chalk[y0:y1] = valid

        # Only accepted pixels need a chalk median. Zero-count pixels retain bg.
        selected = valid & (counts > 0)
        values = tile[selected]
        values[~is_chalk[selected]] = np.inf
        values.sort(axis=-1)
        selected_counts = counts[selected]
        indices = np.arange(len(selected_counts))
        low = values[indices, (selected_counts - 1) // 2]
        high = values[indices, selected_counts // 2]
        bg[selected] = np.maximum(bg[selected], (low + high) / 2.0)
        fused[y0:y1] = bg

    return fused, valid_chalk


def _single_frame_chalk_mask(gray: np.ndarray) -> np.ndarray:
    """Estimate illumination-invariant binary chalk mask from a single frame."""
    img = gray.astype(np.float32)
    h, w = img.shape
    if h < 8 or w < 8:
        return img > float(np.median(img)) + 20.0
    # Estimate smooth local board background via coarse grid 30th-percentile
    gh, gw = max(2, min(16, h // 16 or 2)), max(2, min(16, w // 16 or 2))
    small = np.asarray(
        Image.fromarray(gray).resize((gw * 8, gh * 8), Image.BILINEAR),
        dtype=np.float32,
    )
    cells = small.reshape(gh, 8, gw, 8).transpose(0, 2, 1, 3).reshape(gh, gw, 64)
    coarse_bg = np.percentile(cells, 30, axis=-1).astype(np.uint8)
    bg = np.asarray(
        Image.fromarray(coarse_bg).resize((w, h), Image.BILINEAR),
        dtype=np.float32,
    )
    gy = np.abs(img[1:, :] - img[:-1, :])
    gy = np.pad(gy, ((1, 0), (0, 0)))
    gx = np.abs(img[:, 1:] - img[:, :-1])
    gx = np.pad(gx, ((0, 0), (1, 0)))
    return (img - bg > 20.0) & ((gx + gy) > 14.0)


def extract_chalk_grid_features(
    image_or_mask: np.ndarray,
    *,
    is_binary_mask: bool = False,
    grid_rows: int = GRID_ROWS,
    grid_cols: int = GRID_COLS,
    bins: int = ORIENTATION_BINS,
) -> np.ndarray:
    """Compute (grid_rows * grid_cols, bins + 1) chalk-stroke HOG descriptors.

    Operates strictly on the binary chalk skeleton/mask so global or smooth
    lighting variations cancel out completely before orientation binning.
    Overlapping spatial patches tolerate minor camera pan/tilt, while keeping
    per-panel locality so partial blackboard erasure does not destroy matches
    on untouched panels.
    """
    mask = (
        image_or_mask.astype(bool, copy=False)
        if is_binary_mask
        else _single_frame_chalk_mask(image_or_mask)
    )
    h, w = mask.shape
    if h < 4 or w < 4:
        return np.zeros((grid_rows * grid_cols, bins + 1), dtype=np.float32)

    # Downsample mask to bounded working resolution for fast vectorized HOG
    target_w = min(w, 320)
    if w > target_w:
        target_h = max(4, round(h * (target_w / w)))
        mask_f = (
            np.asarray(
                Image.fromarray(mask.astype(np.uint8) * 255).resize(
                    (target_w, target_h), Image.BILINEAR
                ),
                dtype=np.float32,
            )
            / 255.0
        )
    else:
        mask_f = mask.astype(np.float32)

    mh, mw = mask_f.shape
    gy = np.zeros_like(mask_f)
    gx = np.zeros_like(mask_f)
    gy[1:-1, :] = mask_f[2:, :] - mask_f[:-2, :]
    gx[:, 1:-1] = mask_f[:, 2:] - mask_f[:, :-2]
    mag = np.hypot(gx, gy)
    angles = np.mod(np.arctan2(gy, gx), np.pi)
    bin_idx = np.clip((angles / np.pi * bins).astype(np.int32), 0, bins - 1)

    out = np.zeros((grid_rows * grid_cols, bins + 1), dtype=np.float32)
    cell_h = mh / grid_rows
    cell_w = mw / grid_cols
    margin_y = 0.2 * cell_h
    margin_x = 0.2 * cell_w

    idx = 0
    for r in range(grid_rows):
        y0 = max(0, round(r * cell_h - margin_y))
        y1 = min(mh, round((r + 1) * cell_h + margin_y))
        for c in range(grid_cols):
            x0 = max(0, round(c * cell_w - margin_x))
            x1 = min(mw, round((c + 1) * cell_w + margin_x))
            patch_mask = mask_f[y0:y1, x0:x1]
            patch_mag = mag[y0:y1, x0:x1]
            patch_bin = bin_idx[y0:y1, x0:x1]
            density = float(np.mean(patch_mask > 0.25)) if patch_mask.size else 0.0
            if density > 1e-4:
                hist = np.bincount(
                    patch_bin.ravel(),
                    weights=patch_mag.ravel(),
                    minlength=bins,
                )[:bins].astype(np.float32)
                norm = float(np.linalg.norm(hist))
                if norm > 1e-6:
                    hist /= norm
                out[idx, :bins] = hist
            out[idx, bins] = density
            idx += 1
    return out


def chalk_grid_similarity(
    query_desc: np.ndarray | None,
    candidate_desc: np.ndarray | None,
    *,
    grid_rows: int = GRID_ROWS,
    grid_cols: int = GRID_COLS,
) -> float:
    """Compare two chalk-grid descriptors with partial-board & shift tolerance."""
    if query_desc is None or candidate_desc is None:
        return 0.0
    if query_desc.shape != candidate_desc.shape or query_desc.ndim != 2:
        return 0.0
    num_patches, feat_dim = query_desc.shape
    if num_patches != grid_rows * grid_cols or feat_dim < 2:
        return 0.0
    bins = feat_dim - 1
    q_hist = query_desc[:, :bins]
    q_dens = query_desc[:, bins]
    c_hist = candidate_desc[:, :bins]
    c_dens = candidate_desc[:, bins]

    active = [i for i in range(num_patches) if q_dens[i] > 1.5e-3]
    if not active:
        return 0.0

    patch_scores: list[float] = []
    for idx in active:
        if c_dens[idx] <= 1.5e-3:
            patch_scores.append(0.0)
            continue
        cos = float(np.dot(q_hist[idx], c_hist[idx]))
        dens_ratio = min(q_dens[idx], c_dens[idx]) / max(q_dens[idx], c_dens[idx], 1e-6)
        score = cos * (0.65 + 0.35 * (dens_ratio**0.5))
        patch_scores.append(score)

    # Average over the top half of active query patches so partial erasure of
    # half the blackboard still yields strong recall for untouched panels,
    # while non-overlapping panels contribute 0.0.
    patch_scores.sort(reverse=True)
    keep = (len(patch_scores) + 1) // 2
    return float(np.mean(patch_scores[:keep]))


def _apply_crop(arr: np.ndarray, crop: tuple[float, float, float, float]) -> np.ndarray:
    x0, y0, x1, y1 = crop
    h, w = arr.shape
    cx0 = max(0, round(x0 * w))
    cy0 = max(0, round(y0 * h))
    cx1 = min(w, round(x1 * w))
    cy1 = min(h, round(y1 * h))
    if cx0 >= cx1 or cy0 >= cy1:
        return arr  # Keep the full frame for a degenerate crop.
    return arr[cy0:cy1, cx0:cx1]


def _resize_width(arr: np.ndarray, max_width: int) -> np.ndarray:
    if max_width <= 0:
        return arr
    w = arr.shape[1]
    if w <= max_width:
        return arr
    ratio = max_width / w
    new_h = max(1, round(arr.shape[0] * ratio))
    img = Image.fromarray(arr)
    img = img.resize((max_width, new_h), Image.LANCZOS)
    return np.asarray(img, dtype=np.uint8)


def _fft_align(frames: np.ndarray, *, estimate_width: int = 640) -> np.ndarray:
    """Register every frame to the middle frame via FFT phase correlation."""
    N, bh, bw = frames.shape
    ref_idx = N // 2
    step = max(1, int(np.ceil(bw / max(1, estimate_width))))
    if step > 1:
        small = frames[:, ::step, ::step]
    else:
        small = frames
    _n, ah, aw = small.shape
    ref = small[ref_idx].astype(np.float32, copy=False)
    win = np.outer(np.hanning(ah), np.hanning(aw)).astype(np.float32)
    F_ref = np.fft.fft2(ref * win)

    aligned = np.empty_like(frames)
    for i in range(N):
        F_cur = (
            F_ref
            if i == ref_idx
            else np.fft.fft2(small[i].astype(np.float32, copy=False) * win)
        )
        cross = F_ref * np.conj(F_cur)
        cp = cross / (np.abs(cross) + 1e-12)
        r = np.fft.ifft2(cp).real
        r = np.fft.fftshift(r)
        py, px = np.unravel_index(np.argmax(r), r.shape)
        dy = round((py - ah // 2) * (bh / ah))
        dx = round((px - aw // 2) * (bw / aw))
        aligned[i] = np.roll(frames[i], shift=(dy, dx), axis=(0, 1))

    return aligned
