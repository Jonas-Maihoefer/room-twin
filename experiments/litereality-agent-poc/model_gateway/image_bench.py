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

GATEWAY EXCEPTION: OpenRouter serves these image-only models exclusively on its Images API
(`POST /api/v1/images`); `/chat/completions` returns 404 "image generation model", and the pinned
LiteLLM proxy does not route to that API. So this benchmark calls OpenRouter directly with the
provider key from `.env` (never printed or stored). Request records are written here instead of
the gateway spend log. Routing the image stage through the gateway is an open item.

Full-size outputs go to --out-dir (outside Git); results JSON and small thumbnails go to
results/. Cost is OpenRouter's `usage.cost`. A successful request without a cost value stops the
run, because the budget can then not be enforced. Before each request the worst-case price from
EST_USD is checked against the remaining budget.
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

OPENROUTER_IMAGES = "https://openrouter.ai/api/v1/images"
# Three cheapest reference-capable models on 2026-12-01 (GET /api/v1/images/models/<id>/endpoints):
MODELS = ["tencent/hy-image-v3.5-preview", "black-forest-labs/flux-3-image-klein", "meta/muse-image"]
# Upper estimate per request in USD, used only for the pre-request budget check.
EST_USD = {"tencent/hy-image-v3.5-preview": 0.03, "black-forest-labs/flux-3-image-klein": 0.009,
           "meta/muse-image": 0.01}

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


def read_env(path: Path) -> dict[str, str]:
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def call(key: str, model: str, prompt: str, sheet_png: bytes, session: str, timeout: int = 300) -> dict:
    body = {"model": model, "prompt": prompt, "n": 1, "resolution": "1K", "aspect_ratio": "1:1",
            "response_format": "b64_json", "session_id": session,
            "input_references": [{"type": "image_url", "image_url": {
                "url": "data:image/png;base64," + base64.b64encode(sheet_png).decode()}}]}
    req = urllib.request.Request(OPENROUTER_IMAGES, data=json.dumps(body).encode(), method="POST")
    req.add_header("Authorization", f"Bearer {key}")
    req.add_header("Content-Type", "application/json")
    t0 = time.monotonic()
    rec = {"model": model, "endpoint": "openrouter /api/v1/images",
           "started_utc": dt.datetime.now(dt.timezone.utc).isoformat()}
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status, raw = resp.status, resp.read().decode()
    except urllib.error.HTTPError as e:
        status, raw = e.code, e.read().decode(errors="replace")
    except Exception as e:  # noqa: BLE001
        return {**rec, "status": None, "error": f"{type(e).__name__}: {e}", "seconds": round(time.monotonic() - t0, 1)}
    rec.update(status=status, seconds=round(time.monotonic() - t0, 1))
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return {**rec, "error": raw[:400]}
    if status != 200:
        err = data.get("error", data)
        return {**rec, "error": str(err.get("message", err) if isinstance(err, dict) else err)[:600]}
    usage = data.get("usage") or {}
    rec.update(usage={k: v for k, v in usage.items() if k != "cost_details"},
               cost_usd=usage.get("cost"))  # provider-reported; None means unknown, never 0
    items = data.get("data") or []
    rec["image_count"] = len(items)
    first = items[0] if items else {}
    rec["media_type"] = first.get("media_type")
    rec["_b64"] = first.get("b64_json")
    return rec


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out-dir", default=str(Path.home() / "litereality-out" / "image_bench"))
    ap.add_argument("--max-usd", type=float, default=0.90, help="hard stop: no new request once spent >= this")
    ap.add_argument("--models", nargs="*", default=MODELS)
    ap.add_argument("--objects", nargs="*", default=list(OBJECTS))
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    stamp = dt.date.today().isoformat()
    out_dir = Path(args.out_dir) / stamp
    thumbs = HERE / "results" / f"image_bench_{stamp}"
    out_dir.mkdir(parents=True, exist_ok=True)
    thumbs.mkdir(parents=True, exist_ok=True)

    sheets = {}
    for name in args.objects:
        category, views = OBJECTS[name]
        sheet = make_sheet(views)
        buf = io.BytesIO()
        sheet.save(buf, format="PNG")
        sheets[name] = (category, buf.getvalue(), build_prompt(name, category, len(views)))
        sheet.save(out_dir / f"{name}_input2imagegen.png")
        t = sheet.copy(); t.thumbnail((320, 320)); t.save(thumbs / f"{name}_sheet.jpg", quality=80)
        (out_dir / f"{name}_prompt.txt").write_text(sheets[name][2], encoding="utf-8")
    print(f"{len(sheets)} evidence sheets in {out_dir}")
    if args.dry_run:
        return 0

    key = read_env(HERE / ".env")["OPENROUTER_API_KEY"]
    session = "issue29-image-bench-" + dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    spent = 0.0
    results = []
    for model in args.models:
        for name, (category, png, prompt) in sheets.items():
            if spent + EST_USD.get(model, 0.05) > args.max_usd:
                print(f"budget cap: {spent:.4f} spent + {EST_USD.get(model, 0.05)} estimate > {args.max_usd}, stopping")
                break
            rec = call(key, model, prompt, png, session)
            rec.update(object=name, category=category)
            b64 = rec.pop("_b64", None)
            if b64:
                raw = base64.b64decode(b64)
                img = Image.open(io.BytesIO(raw)).convert("RGB")
                fname = f"{name}_{model.split('/')[-1]}.png"
                img.save(out_dir / fname)
                t = img.copy(); t.thumbnail((320, 320)); t.save(thumbs / fname.replace(".png", ".jpg"), quality=80)
                rec.update(output_file=fname, output_size=list(img.size))
            cost = rec.get("cost_usd")
            if isinstance(cost, (int, float)):
                spent += float(cost)
            results.append(rec)
            print(f"{model:18s} {name:14s} status={rec.get('status')} images={rec.get('image_count')} "
                  f"{rec.get('seconds')}s cost={cost} spent={spent:.4f} {(rec.get('error') or '')[:200]}")
            if rec.get("status") == 200 and not isinstance(cost, (int, float)):
                print("cost unknown for a successful request: stopping, the budget cannot be enforced")
                break
            time.sleep(3)
        else:
            continue
        break
    (thumbs / "results.json").write_text(json.dumps({
        "run_utc": dt.datetime.now(dt.timezone.utc).isoformat(), "spent_usd": round(spent, 6),
        "max_usd": args.max_usd, "results": results}, indent=2), encoding="utf-8")
    print(f"spent {spent:.4f} USD; results in {thumbs}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
