"""Reference-image benchmark (issue #29). Needs Pillow.

    python image_bench.py --dry-run          # build evidence sheets + prompts only, no requests
    python image_bench.py --max-usd 0.90     # run all models x objects, stop before the cap

Rebuilds upstream's reference-image step for a few objects from backend/testdata:
  * evidence sheet: 1024x1024 black canvas, one dominant view + up to four support tiles
    (same layout as upstream `make_weighted_input_sheet`)
  * prompt: upstream `build_prompt` + the clean/background clauses of `generate_reference`
    (LiteReality-Agent @ 28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1, Apache-2.0, text copied
    verbatim apart from the category data below)
and sends sheet + prompt to each image model.

The image stage runs outside the LiteLLM gateway: OpenRouter serves image-only models only on its
Images API (`POST /api/v1/images`), which the pinned proxy does not route. Calls go through
`image_client.py` with the separate image-stage key `OPENROUTER_IMAGE_API_KEY` (own credit limit
on OpenRouter); every attempt becomes a request record in results/.../records.jsonl, and the run
total is reconciled against OpenRouter's usage counter for that key.

Full-size outputs go to --out-dir (outside Git); records, summary and thumbnails go to results/.
"""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import io
import json
import time
import urllib.error
import urllib.request
from pathlib import Path

from PIL import Image

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
FRAMES = REPO / "backend" / "testdata" / "test_frames"

# Three cheapest reference-capable models on 2026-12-01 (GET /api/v1/images/models/<id>/endpoints):
MODELS = ["tencent/hy-image-v3.5-preview", "black-forest-labs/flux-3-image-klein", "meta/muse-image"]

# Views per object: (frame, x0, y0, x1, y1) as fractions of the upright photo. First = primary.
OBJECTS = {
    "Table0": ("table", [("0031", .05, .25, .98, .97), ("0034", .0, .25, .97, 1.0), ("0103", .0, .5, .65, 1.0)]),
    "Refrigerator0": ("refrigerator", [("0010", .55, .15, 1.0, 1.0), ("0007", .55, .15, 1.0, 1.0),
                                       ("0022", .55, .12, 1.0, 1.0), ("0019", .0, .3, .5, 1.0)]),
    "Stool0": ("stool", [("0037", .55, .12, .98, .55), ("0055", .25, .25, .7, .95), ("0052", .25, .4, .6, .95)]),
}

# Upstream CATEGORY_HINTS / CATEGORY_COMPANIONS for these categories (object_references.py).
HINTS = {
    "table": "the tabletop shape (round/oval/rectangular) and thickness; the EXACT support type and count — single "
             "pedestal vs 3/4 legs vs trestle vs panel ends; apron and stretcher bars; edge profile; leg cross-section "
             "(round/square/tapered); the material and finish of the top vs the base (wood, laminate, metal); remove "
             "everything resting on the tabletop (cups, papers, laptops, decor)",
    "refrigerator": "the body proportions; the door split (single/double/French, freezer on top or bottom); handles; "
                    "a water/ice dispenser if present; the finish and color; the toe grille",
    "stool": "the seat shape; the leg type and count; any footrest ring or gas-lift base; height; material",
}
COMPANIONS = {"table": "chairs, stools, benches", "stool": "tables, counters, and any other stool"}


def upright(frame: str) -> Image.Image:
    return Image.open(FRAMES / f"frame_{frame}.jpg").convert("RGB").rotate(-90, expand=True)


def paste_fit(canvas: Image.Image, img: Image.Image, box: tuple[int, int, int, int]) -> None:
    w, h = box[2] - box[0], box[3] - box[1]
    im = img.copy()
    im.thumbnail((w, h), Image.Resampling.LANCZOS)
    canvas.paste(im, (box[0] + (w - im.width) // 2, box[1] + (h - im.height) // 2))


def make_sheet(views: list) -> Image.Image:
    """Upstream layout: primary in (132, 44, 892, 760), four support boxes along the bottom."""
    crops = []
    for frame, x0, y0, x1, y1 in views:
        im = upright(frame)
        W, H = im.size
        crops.append(im.crop((int(x0 * W), int(y0 * H), int(x1 * W), int(y1 * H))))
    canvas = Image.new("RGB", (1024, 1024), (0, 0, 0))
    paste_fit(canvas, crops[0], (132, 44, 892, 760))
    boxes = [(96, 796, 304, 984), (316, 796, 524, 984), (536, 796, 744, 984), (756, 796, 964, 984)]
    for crop, box in zip(crops[1:5], boxes):
        paste_fit(canvas, crop, box)
    return canvas


def build_prompt(object_name: str, category: str, evidence_count: int) -> str:
    hints = HINTS.get(category, "object silhouette, proportions, structure, material, and color")
    companions = COMPANIONS.get(category)
    solo = (
        f" RENDER EXACTLY ONE OBJECT — the {category} alone, nothing else in frame."
        + (f" The evidence almost certainly shows {companions} around it; those are separate objects "
           "that this pipeline captures and rebuilds on their own, so drawing any of them here puts "
           "a duplicate in the scene. Render none of them, not even partially or in shadow." if companions else "")
    )
    prompt = (
        f"The input image is a visual-only evidence sheet for one scanned object: {object_name}, "
        f"category {category}. The large upper tile is the primary view and should define the "
        f"object identity and front-biased orientation. The {max(0, evidence_count - 1)} smaller "
        "bottom tiles are secondary evidence only; use them to verify hidden sides and structural "
        "details, not as separate objects. Some views may be noisy, partially occluded, or contain "
        "nearby room content. Create one clean object-only 3D-asset reference "
        f"render of the furniture/object itself.{solo} Use a front-biased three-quarter view, upright and "
        "centered, with the full object visible from top to bottom. Preserve the real object type: "
        "if it is wall-mounted or wall-hanging, keep it wall-mounted/wall-hanging and do not turn it "
        "into a freestanding cabinet; if it is freestanding, keep its base/legs/supports. Preserve "
        "structural facts exactly when visible: number of drawers, doors, shelves, handles, legs, panels, "
        "cushions, and major openings. For this category, preserve: "
        f"{hints}. Remove loose clutter and unrelated items sitting on, inside, beside, or in front of "
        "the furniture, including books, cups, bags, boxes, electronics, decor, papers, room background, "
        "floor, wall, other furniture, labels, text, borders, and the collage layout. Do not remove parts "
        "that are physically attached to the furniture. Do not invent decorative details or extra drawers, "
        "shelves, legs, handles, or objects not supported by the references. "
        "STRUCTURE FIDELITY: reproduce the object's overall construction and the EXACT COUNT of every repeated "
        "element the evidence shows (drawers, doors, shelves, legs, panels, cushions, sink bowls). Do NOT drop, "
        "merge, omit, or simplify a real feature — never turn a panelled, glazed, or multi-drawer piece into a "
        "plain box, and never reduce a 3-leg/4-leg/pedestal base to a different count. Match reality: neither add "
        f"nor remove structure. Use a solid pure black background edge-to-edge. Final check before you render: "
        f"exactly one {category} fills the frame and no other object appears anywhere in the image."
    )
    clean = (
        "\n\nRender ONLY this single object as a clean photoreal PBR asset — remove loose clutter and "
        "scene (coats, bags, papers, people, room background, floor, added text or borders), but KEEP "
        "every fixture that is physically part of the object (e.g. hooks, handles, hinges, rails). Even "
        "studio lighting, no cast shadow, centered and fully visible. Reproduce the object's real "
        "structure and the EXACT COUNT of every repeated part (panels, glazed panes, drawers, doors, "
        "shelves, legs, hooks); do NOT simplify, drop, merge, or invent any real feature (e.g. never "
        "flatten a glazed/panelled surface into a plain one, and never add glazing that is not there)."
    )
    return prompt + clean + " Place it on a SOLID PURE BLACK (#000000) background."


def key_usage(key: str) -> float | None:
    """Total spend of a key according to OpenRouter (GET /api/v1/key), None if unavailable."""
    req = urllib.request.Request("https://openrouter.ai/api/v1/key", headers={"Authorization": f"Bearer {key}"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return float(json.loads(r.read())["data"]["usage"])
    except Exception:  # noqa: BLE001
        return None


def main() -> int:
    import image_client as ic
    from records import RecordLog, RunContext, summarize

    ap = argparse.ArgumentParser()
    ap.add_argument("--out-dir", default=str(Path.home() / "litereality-out" / "image_bench"))
    ap.add_argument("--max-usd", type=float, default=0.90, help="client-side budget for this run")
    ap.add_argument("--models", nargs="*", default=MODELS, help="each model is benchmarked on its own (no fallback)")
    ap.add_argument("--objects", nargs="*", default=list(OBJECTS))
    ap.add_argument("--tag", default=None, help="results folder suffix (default: date)")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    now = dt.datetime.now(dt.timezone.utc)
    tag = args.tag or now.date().isoformat()
    out_dir = Path(args.out_dir) / tag
    res_dir = HERE / "results" / f"image_bench_{tag}"
    out_dir.mkdir(parents=True, exist_ok=True)
    res_dir.mkdir(parents=True, exist_ok=True)

    sheets = {}
    for name in args.objects:
        category, views = OBJECTS[name]
        sheet = make_sheet(views)
        buf = io.BytesIO()
        sheet.save(buf, format="PNG")
        sheets[name] = (category, buf.getvalue(), build_prompt(name, category, len(views)))
        sheet.save(out_dir / f"{name}_input2imagegen.png")
        t = sheet.copy(); t.thumbnail((320, 320)); t.save(res_dir / f"{name}_sheet.jpg", quality=80)
        (out_dir / f"{name}_prompt.txt").write_text(sheets[name][2], encoding="utf-8")
    print(f"{len(sheets)} evidence sheets in {out_dir}")
    if args.dry_run:
        return 0

    key = ic.load_key(HERE / ".env")  # image-stage key with its own OpenRouter credit limit
    log = RecordLog(res_dir / "records.jsonl")
    client = ic.ImageClient(key=key, log=log, budget_usd=args.max_usd)
    run_id = "issue29-image-bench-" + now.strftime("%Y%m%dT%H%M%SZ")
    before = key_usage(key)
    for model in args.models:
        stop = False
        for name, (category, png, prompt) in sheets.items():
            ctx = RunContext(run_id=run_id, session_id=run_id, stage="reference_image",
                             scan_id="backend/testdata", object_name=name)
            try:
                res = client.generate(ctx, prompt, png, [model])
            except ic.BudgetExceeded as e:
                print("budget:", e); stop = True; break
            except ic.ImageStageError as e:
                print(f"{model:40s} {name:14s} FAILED {e}"); continue
            img = Image.open(io.BytesIO(res.png)).convert("RGB")
            fname = f"{name}_{model.split('/')[-1]}.png"
            img.save(out_dir / fname)
            t = img.copy(); t.thumbnail((320, 320)); t.save(res_dir / fname.replace(".png", ".jpg"), quality=80)
            rec = res.records[-1]
            print(f"{model:40s} {name:14s} ok {rec.duration_s:5.1f}s cost={res.cost_usd} spent={client.spent_usd:.4f}")
            time.sleep(2)
        if stop:
            break

    run_records = [r for r in log.read() if r["run_id"] == run_id]
    summary = summarize(run_records)
    # Reconciliation against OpenRouter's own counter for this key (it may lag a few seconds).
    after = None
    for _ in range(6):
        time.sleep(5)
        after = key_usage(key)
        if before is not None and after is not None and after - before >= summary["total"]["cost_known_usd"] - 1e-9:
            break
    recon = {"key_usage_before_usd": before, "key_usage_after_usd": after,
             "provider_delta_usd": None if before is None or after is None else round(after - before, 6),
             "records_known_usd": summary["total"]["cost_known_usd"],
             "records_cost_complete": summary["total"]["cost_complete"]}
    if recon["provider_delta_usd"] is not None:
        recon["difference_usd"] = round(recon["provider_delta_usd"] - recon["records_known_usd"], 6)
    (res_dir / f"summary_{run_id}.json").write_text(json.dumps({"run_id": run_id, "summary": summary,
                                                                 "reconciliation": recon}, indent=2), encoding="utf-8")
    print("records:", summary["total"])
    print("reconciliation:", recon)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
