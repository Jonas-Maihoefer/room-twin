"""Run real CPU GroundingDINO and DINOv2 inference through the production worker."""

from __future__ import annotations

import argparse
import json
import os
import platform
import statistics
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path


def _percentile(values: list[float], percentile: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round((len(ordered) - 1) * percentile))]


def _peak_memory_bytes() -> int | None:
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            class ProcessMemoryCounters(ctypes.Structure):
                _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]

            counters = ProcessMemoryCounters()
            counters.cb = ctypes.sizeof(counters)
            get_memory = ctypes.windll.psapi.GetProcessMemoryInfo
            get_memory(ctypes.windll.kernel32.GetCurrentProcess(), ctypes.byref(counters), counters.cb)
            return int(counters.PeakWorkingSetSize)
        except (OSError, AttributeError, ValueError):
            return None
    try:
        import resource

        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return int(peak if platform.system() == "Darwin" else peak * 1024)
    except (ImportError, OSError, AttributeError):
        return None


def _peak_worker_memory_bytes(pid: int | None) -> int | None:
    if pid is None:
        return None
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            class Counters(ctypes.Structure):
                _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]

            handle = ctypes.windll.kernel32.OpenProcess(0x0400 | 0x0010, False, pid)
            if not handle:
                return None
            try:
                counters = Counters()
                counters.cb = ctypes.sizeof(counters)
                if ctypes.windll.psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
                    return int(counters.PeakWorkingSetSize)
            finally:
                ctypes.windll.kernel32.CloseHandle(handle)
        except (OSError, AttributeError, ValueError):
            return None
    try:
        status = Path(f"/proc/{pid}/status").read_text(encoding="utf-8")
        for line in status.splitlines():
            if line.startswith("VmHWM:"):
                return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        return None
    return None


def _installed_ram_bytes() -> int | None:
    try:
        if hasattr(os, "sysconf"):
            return int(os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE"))
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes

            class MemoryStatus(ctypes.Structure):
                _fields_ = [("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD),
                    ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

            status = MemoryStatus()
            status.dwLength = ctypes.sizeof(status)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return int(status.ullTotalPhys)
    except (OSError, AttributeError, ValueError):
        pass
    return None


def main(argv: list[str] | None = None) -> int:
    total_started = time.perf_counter()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream", type=Path, required=True, help="Pinned LiteReality-Agent checkout after install_upstream.py")
    parser.add_argument("--image", type=Path, action="append", required=True, help="Upright RGB image; repeat for batches")
    parser.add_argument("--prompt", default="chair .")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--threads", type=int, default=6)
    parser.add_argument("--iterations", type=int, default=3, help="Warm repeats for each model and batch")
    parser.add_argument("--benchmark", action="store_true", help="Repeat warm measurements; requires multiple images")
    parser.add_argument("--annotated", action="store_true", help="Write detections.png")
    args = parser.parse_args(argv)
    if args.threads <= 0 or args.iterations <= 0:
        parser.error("--threads and --iterations must be positive integers")
    images = [p.resolve() for p in args.image]
    if len(images) > 16:
        parser.error("The smoke utility accepts at most 16 images per run (the upstream DINOv2 batch limit).")
    if args.benchmark and len(images) < 2:
        parser.error("--benchmark requires at least two representative images")
    repeats = args.iterations if args.benchmark else 1
    for path in images:
        if not path.is_file():
            parser.error(f"image does not exist: {path}")
    upstream = args.upstream.resolve()
    service_source = upstream / "src/litereality_agent/models/grounding_dino/service.py"
    registry_source = upstream / "src/litereality_agent/models/registry.py"
    if not service_source.is_file() or not registry_source.is_file():
        parser.error(f"not a LiteReality-Agent checkout: {upstream}")
    try:
        head = subprocess.run(["git", "-C", str(upstream), "rev-parse", "HEAD"], check=True,
            capture_output=True, text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError) as exc:
        parser.error(f"cannot verify upstream checkout revision: {exc}")
    if head != "28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1":
        parser.error(f"upstream checkout must be pinned at 28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1; found {head}")
    if "force_cpu=True" not in registry_source.read_text(encoding="utf-8"):
        parser.error("CPU integration is not installed; run install_upstream.py on this pinned checkout first")
    sys.path.insert(0, str(upstream / "src"))
    os.environ.update({
        "LR_DINO_BACKEND": "cpu",
        "LR_DINO_PYTHON": sys.executable,
        "LR_DINO_CPU_THREADS": str(args.threads),
    })

    try:
        from litereality_agent.models.registry import detection_from_settings
        from litereality_agent.settings import load_settings
        from PIL import Image, ImageDraw
        import PIL
        import numpy as np
        import torch
        import torchvision
        import transformers
    except Exception as exc:
        parser.error(f"Cannot load isolated CPU DINO dependencies: {type(exc).__name__}: {exc}")
    for path in images:
        try:
            with Image.open(path) as image:
                image.verify()
        except Exception as exc:
            parser.error(f"image cannot be decoded: {path}: {exc}")

    settings = load_settings(root=upstream)
    settings.dino_backend = "cpu"
    settings.dino_python = Path(sys.executable)
    settings.dino_cpu_threads = args.threads
    service = detection_from_settings(settings)
    args.output.mkdir(parents=True, exist_ok=True)
    results: dict = {
        "schema_version": 1,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "backend": settings.dino_backend,
        "configured_device": "cpu",
        "python": sys.executable,
        "threads": args.threads,
        "models": {"grounding_dino": settings.dino_model, "dinov2": settings.dino_embed_model},
        "images": [],
        "timings_seconds": {},
        "benchmark": {"enabled": args.benchmark, "iterations": repeats, "batch_sizes": [1, min(len(images), 16)]},
        "hardware": {"os": platform.platform(), "cpu": platform.processor(), "ram_bytes": _installed_ram_bytes()},
        "dependencies": {"torch": torch.__version__, "torchvision": torchvision.__version__, "transformers": transformers.__version__, "pillow": PIL.__version__, "numpy": np.__version__},
    }
    try:
        start = time.perf_counter()
        health = service.health()
        results["timings_seconds"]["worker_startup"] = time.perf_counter() - start
        results["effective_device"] = health.get("device")
        results["effective_threads"] = health.get("threads")
        if health.get("device") != "cpu":
            raise RuntimeError(f"Explicit CPU worker reported device={health.get('device')!r}")

        detection_times: list[float] = []
        detections_by_image = []
        for index, path in enumerate(images):
            image = Image.open(path).convert("RGB")
            start = time.perf_counter()
            detections = service.detect(str(path), args.prompt, upright=False)
            elapsed = time.perf_counter() - start
            detection_times.append(elapsed)
            detections_by_image.append(detections)
            results["images"].append({"path": str(path), "width": image.width, "height": image.height,
                "detections": [{"box_xyxy": list(det.box_xyxy), "label": det.label, "score": det.score} for det in detections]})
            if args.annotated:
                canvas = image.copy()
                draw = ImageDraw.Draw(canvas)
                for det in detections:
                    x1, y1, x2, y2 = det.box_xyxy
                    draw.rectangle((x1, y1, x2, y2), outline="lime", width=3)
                    draw.text((x1, y1), f"{det.label} {det.score:.3f}", fill="lime")
                canvas.save(args.output / f"detection-{index:02}.jpg", quality=92)

        warm_detection_times = []
        for _ in range(repeats):
            for path in images:
                start = time.perf_counter()
                service.detect(str(path), args.prompt, upright=False)
                warm_detection_times.append(time.perf_counter() - start)

        results["timings_seconds"]["grounding_dino_cold_first_call_including_model_load_and_possible_download"] = detection_times[0]
        results["timings_seconds"]["grounding_dino_warm_per_image"] = {
            "median": statistics.median(warm_detection_times),
            "range": [min(warm_detection_times), max(warm_detection_times)],
            "p95": _percentile(warm_detection_times, .95),
            "samples_seconds": warm_detection_times,
        }

        first_embedding_started = time.perf_counter()
        first_embedding = service.embed([str(images[0])], upright=False)
        embedding_cold = time.perf_counter() - first_embedding_started
        single_embedding_times: list[float] = []
        for _ in range(repeats):
            for path in images:
                start = time.perf_counter()
                service.embed([str(path)], upright=False)
                single_embedding_times.append(time.perf_counter() - start)
        batch_paths = [str(path) for path in images[:16]]
        embeddings = []
        batch_times: list[float] = []
        for _ in range(repeats):
            start = time.perf_counter()
            embeddings = service.embed(batch_paths, upright=False)
            batch_times.append(time.perf_counter() - start)
        embedding_dim = None
        norms = []
        if len(embeddings) != len(batch_paths):
            raise RuntimeError(f"Expected {len(batch_paths)} embeddings, received {len(embeddings)}")
        for vector in embeddings:
            array = np.asarray(vector, dtype=np.float32)
            if array.size == 0 or not np.isfinite(array).all():
                raise RuntimeError("DINOv2 returned an empty or non-finite embedding")
            norm = float(np.linalg.norm(array))
            if not 0.99 <= norm <= 1.01:
                raise RuntimeError(f"DINOv2 embedding is not L2-normalized (norm={norm:.6f})")
            embedding_dim = int(array.size)
            norms.append(norm)
        if settings.dino_embed_model == "facebook/dinov2-small" and embedding_dim != 384:
            raise RuntimeError(f"Expected 384 dimensional DINOv2-small embedding, got {embedding_dim}")
        if len(first_embedding) != 1:
            raise RuntimeError("DINOv2 did not return one embedding for the cold single-image request")
        results["embeddings"] = embeddings
        results["embedding_dimension"] = embedding_dim
        results["embedding_norms"] = norms
        results["timings_seconds"]["dinov2_cold_first_call_including_model_load_and_possible_download"] = embedding_cold
        results["timings_seconds"]["dinov2_warm_single_image"] = {
            "median": statistics.median(single_embedding_times),
            "range": [min(single_embedding_times), max(single_embedding_times)],
            "p95": _percentile(single_embedding_times, .95), "samples_seconds": single_embedding_times,
        }
        results["timings_seconds"]["dinov2_warm_batch"] = {
            "batch_size": len(batch_paths), "median": statistics.median(batch_times),
            "range": [min(batch_times), max(batch_times)],
            "p95": _percentile(batch_times, .95), "samples_seconds": batch_times,
        }
        results["status"] = "passed"
    except Exception as exc:
        results["status"] = "failed"
        results["error"] = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        results["ended_at"] = datetime.now(timezone.utc).isoformat()
        results["timings_seconds"]["total_wall_clock"] = time.perf_counter() - total_started
        results["peak_caller_memory_bytes"] = _peak_memory_bytes()
        results["peak_worker_memory_bytes"] = _peak_worker_memory_bytes(
            service._proc.pid if service._proc is not None else None
        )
        service.close()
        (args.output / "dino-results.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(json.dumps({key: results[key] for key in ("status", "effective_device", "effective_threads", "models", "timings_seconds")}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
