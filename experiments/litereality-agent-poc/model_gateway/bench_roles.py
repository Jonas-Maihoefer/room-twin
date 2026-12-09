"""Preliminary role benchmark through the gateway (issue #29). Needs Pillow.

    python bench_roles.py [--models or/gemma-4-31b ...] [--sleep 4]

Fixed test set from backend/testdata (and the reference images of image_bench.py), fixed scoring.
Every trial (also failures) is a request record and a CSV row. Inputs are built under
~/litereality-out/role_bench (outside Git); results go to results/role_bench_<date>/.

Scoring per trial, 0..3 points:
  VLM roles  valid JSON (1) + required keys present (1) + expected answer (1)
  agentic    a tool was called (1) + arguments parse and fit the schema (1) + arguments correct (1)
The agentic cases only test tool calling and vision+tools of the model; real agent quality needs
C's harness (#28) and is out of scope here.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import re
import time
from pathlib import Path

from PIL import Image, ImageOps

import vlm_client as vc
from records import RunContext, new_id, utc_now

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
FRAMES = REPO / "backend" / "testdata" / "test_frames"
REFS = Path.home() / "litereality-out" / "image_bench" / "2026-12-01"  # from image_bench.py
WORK = Path.home() / "litereality-out" / "role_bench"

MODELS = ["tu/qwen3.8-27b", "tu/ministral-3-14b", "tu/mistral-medium-3.5", "tu/glm-5.3-flash", "tu/qwen3.8-27b-gwdg"]

# upstream classify prompt/schema (classify_complexity.py @ 28ffe1fd)
ROUTE_SCHEMA_KEYS = ["route", "complexity", "is_organic", "primitive_buildable", "reason"]
CLASSIFY_PROMPT = (
    "You are deciding HOW to generate a 3D asset for a scanned indoor object.\n\nThe image is a clean, object-only "
    "reference render of a single {category} (approx real-world dimensions W x H x D = {dims} meters).\n\nChoose one of "
    "two generation methods:\n\n- \"procedural\": build it in Blender from PRIMITIVES (boxes, cylinders, revolved or "
    "extruded profiles) plus PBR materials. Pick this when the geometry is SIMPLE and REGULAR — box-like, slab/panel, "
    "or a simple revolve/extrude. Good for: rectangular tables, desks, cabinets, shelves, storage units, fridges, "
    "dishwashers, ovens, flat-panel TVs, simple counters/sinks, boxes, plain benches. Procedural wins here: exact "
    "dimensions, clean topology, editable, lightweight.\n\n- \"trellis\": neural image-to-3D. Pick this when the "
    "geometry is ORGANIC, CURVED, SCULPTED, or visually COMPLEX so that a few primitives cannot capture it well. Good "
    "for: sofas and upholstered/ergonomic chairs, anything with soft cushions or molded shells, plants, decorative or "
    "abstract objects, complex assemblies.\n\nStrong prior: chairs, sofas, and abstract/organic objects almost always "
    "need \"trellis\". Regular furniture and box/slab/revolve appliances should be \"procedural\".\n\nJudge from the "
    "actual shape in the image, not just the category name. Return JSON with: route, complexity (low/medium/high), "
    "is_organic, primitive_buildable, a one-sentence reason, and (only if route=procedural) a short primitive_plan "
    "describing the primitives to build it from."
    "\n\nReply with ONLY a JSON object containing exactly these keys: route, complexity, is_organic, "
    "primitive_buildable, reason, primitive_plan."
)
# upstream completeness prompt (completeness_check.py @ 28ffe1fd)
COMPLETENESS_PROMPT = (
    "IMAGE 1 is the REFERENCE of a single object. The remaining images are RENDERS of a 3D model "
    "built to reproduce it (front / closed / open views). Judge only whether the render captures "
    "every SALIENT feature of the reference: the distinct parts (hooks, handles, latches, knobs, "
    "vents, shelves, panels, glazing, trim), their COUNT, and rough placement. IGNORE lighting, "
    "exact colour, background, resolution and micro-detail. "
    'Reply with ONLY a JSON object: {"pass": bool, "missing": ["<feature in the reference that is '
    'absent or clearly wrong in the render>", ...], "notes": "<one short line>"}. '
    "Set pass=true only when nothing salient is missing."
)
# upstream critic prompt (agent/tools/critic/tool.py @ 28ffe1fd)
CRITIC_PROMPT = (
    "You are a strict reconstruction critic. MOST images are a side-by-side: LEFT = the current 3D "
    "render, RIGHT = the real photo from the same pose. Each image's label (shown with it) states its "
    "layout — trust the label. SOME images are a SINGLE real-only reference (e.g. labelled 'REAL "
    "reference — no render side yet' or a real 'stitch'): those have NO render side to grade — use "
    "them only as ground-truth for what the real surface looks like, never fail the item from such an "
    "image alone. Grade ONLY against this goal:\n"
    "GOAL: {goal}\n"
    "Judge whether the RENDER satisfies the goal when compared to the PHOTO (colour, lightness, "
    "finish, presence/placement — whatever the goal names). Be strict: near-misses fail.\n"
    'Reply as JSON: {{"pass": bool, "score": 0-10, "issues": ["concrete, actionable problem", ...]}}. '
    "score 8+ only when it genuinely matches; issues empty when pass=true."
)
JUDGE_PROMPT = (
    "You are grading a 3D-reconstruction pipeline. A meeting room was scanned and each chair instance was cropped "
    "out. Attached is ONE montage image per chair: {listing}.\nEach montage shows views of the SAME chair instance, "
    "labeled with its name.\n\nYour job: group these {n} chair instances by TYPE (which physical product model they "
    "are), so downstream we build ONE 3D asset per type and place it at every instance of that type.\n\nTwo instances "
    "are the SAME type ONLY if ALL of these agree:\n  - frame / leg material: wood  vs  bright metal/chrome  vs  black "
    "metal/plastic\n  - armrests: none / wood / metal / padded-black\n  - seat + back upholstery colour\n  - base style: "
    "cantilever (sled) vs four-leg vs swivel\nPrefer to SPLIT when materials or the object type clearly differ.\n\n"
    "Output ONLY a fenced ```json block (no prose) with this exact shape:\n{{\n  \"types\": [\n    {{\"type_id\": \"T0\", "
    "\"signature\": {{\"frame_material\": \"...\", \"armrests\": \"...\", \"seat_color\": \"...\", \"base\": \"...\"}}, "
    "\"members\": [\"Chair0\", \"...\"], \"confidence\": \"high|medium|low\", \"notes\": \"one short line\"}}\n  ]\n}}\n"
    "Every chair name must appear in exactly one type."
)

TOOL_DIMS = {"type": "function", "function": {
    "name": "set_object_dimensions", "description": "Record the measured size of one object in the room.",
    "parameters": {"type": "object", "properties": {"name": {"type": "string"}, "width_m": {"type": "number"},
                   "depth_m": {"type": "number"}, "height_m": {"type": "number"}},
                   "required": ["name", "width_m", "depth_m", "height_m"]}}}
TOOL_ADD = {"type": "function", "function": {
    "name": "add_object", "description": "Add one object to the room program, with its category and main colour.",
    "parameters": {"type": "object", "properties": {"category": {"type": "string"}, "color": {"type": "string"}},
                   "required": ["category", "color"]}}}


def upright_crop(frame: str, box) -> Image.Image:
    im = Image.open(FRAMES / f"frame_{frame}.jpg").convert("RGB").rotate(-90, expand=True)
    W, H = im.size
    return im.crop((int(box[0] * W), int(box[1] * H), int(box[2] * W), int(box[3] * H)))


def montage(name: str, views: list[Image.Image], path: Path) -> Path:
    s = 340
    canvas = Image.new("RGB", (len(views) * s, s + 40), "white")
    for i, v in enumerate(views):
        v = v.copy(); v.thumbnail((s - 8, s - 8)); canvas.paste(v, (i * s + (s - v.width) // 2, 4 + (s - v.height) // 2))
    from PIL import ImageDraw
    ImageDraw.Draw(canvas).text((6, s + 6), name, fill="black")
    canvas.save(path, quality=90)
    return path


def side_by_side(render: Image.Image, photo: Image.Image, path: Path) -> Path:
    h = 512
    r = ImageOps.contain(render, (512, h)); p = ImageOps.contain(photo, (512, h))
    canvas = Image.new("RGB", (r.width + p.width, h), "white")
    canvas.paste(r, (0, (h - r.height) // 2)); canvas.paste(p, (r.width, (h - p.height) // 2))
    canvas.save(path, quality=90)
    return path


def build_inputs() -> dict[str, Path]:
    WORK.mkdir(parents=True, exist_ok=True)
    f = {}
    for o in ("Table0", "Refrigerator0", "Stool0"):
        f[f"ref_{o}"] = REFS / f"{o}_flux-3-image-klein.png"
    f["ref_Refrigerator0_microwave"] = REFS / "Refrigerator0_hy-image-v3.5-preview.png"  # fridge WITH microwave
    f["render_Table0_muse"] = REFS / "Table0_muse-image.png"
    stool_a, stool_b = upright_crop("0037", (.55, .12, .98, .55)), upright_crop("0055", (.25, .25, .7, .95))
    table = upright_crop("0031", (.05, .25, .98, .97))
    f["m_same_Chair0"] = montage("Chair0", [stool_a], WORK / "same_Chair0.jpg")
    f["m_same_Chair1"] = montage("Chair1", [stool_b], WORK / "same_Chair1.jpg")
    f["m_diff_Chair0"] = montage("Chair0", [stool_a], WORK / "diff_Chair0.jpg")
    f["m_diff_Chair1"] = montage("Chair1", [table], WORK / "diff_Chair1.jpg")
    render = Image.open(REFS / "Table0_flux-3-image-klein.png").convert("RGB")
    f["critic_match"] = side_by_side(render, table, WORK / "critic_match.jpg")
    blue = Image.merge("RGB", (render.split()[2], render.split()[1], render.split()[0]))  # swap R/B: wood turns blue
    f["critic_blue"] = side_by_side(blue, table, WORK / "critic_blue.jpg")
    for k, p in f.items():
        if not Path(p).is_file():
            raise SystemExit(f"missing input {k}: {p} (run image_bench.py first)")
    return f


def parse_json(text: str):
    t = text.strip()
    m = re.search(r"```(?:json)?\s*(.+?)```", t, re.S)
    if m:
        t = m.group(1)
    try:
        return json.loads(t)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", t, re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except json.JSONDecodeError:
                return None
    return None


def cases(f: dict[str, Path]) -> list[dict]:
    c = []
    for obj, cat, dims, expect in [("Table0", "table", "1.40 x 0.75 x 0.70", "procedural"),
                                   ("Refrigerator0", "refrigerator", "0.60 x 1.45 x 0.65", "procedural"),
                                   ("Stool0", "stool", "0.45 x 0.50 x 0.35", None)]:
        c.append({"role": "classify", "case": f"classify_{obj}", "kind": "vlm",
                  "parts": [CLASSIFY_PROMPT.format(category=cat, dims=dims), f[f"ref_{obj}"]],
                  "keys": ROUTE_SCHEMA_KEYS, "check": (lambda d, e=expect: e is None or d.get("route") == e),
                  "expect": expect or "valid route"})
    for tag, groups in (("same", 1), ("diff", 2)):
        c.append({"role": "chair-judge", "case": f"judge_{tag}", "kind": "vlm",
                  "parts": [JUDGE_PROMPT.format(listing="Chair0.jpg, Chair1.jpg", n=2), "Montage Chair0.jpg:",
                            f[f"m_{tag}_Chair0"], "Montage Chair1.jpg:", f[f"m_{tag}_Chair1"]],
                  "keys": ["types"], "check": (lambda d, g=groups: isinstance(d.get("types"), list) and len(d["types"]) == g),
                  "expect": f"{groups} type(s)"})
    c.append({"role": "completeness", "case": "complete_table", "kind": "vlm",
              "parts": ["IMAGE 1 (REFERENCE):", f["ref_Table0"], "IMAGE 2 (preview_front.png):", f["render_Table0_muse"], COMPLETENESS_PROMPT],
              "keys": ["pass", "missing"], "check": lambda d: d.get("pass") is True, "expect": "pass=true"})
    c.append({"role": "completeness", "case": "complete_fridge_missing_microwave", "kind": "vlm",
              "parts": ["IMAGE 1 (REFERENCE):", f["ref_Refrigerator0_microwave"], "IMAGE 2 (preview_front.png):",
                        f["ref_Refrigerator0"], COMPLETENESS_PROMPT],
              "keys": ["pass", "missing"], "check": lambda d: d.get("pass") is False, "expect": "pass=false"})
    goal = "The tabletop colour and finish (light natural wood) match the photo."
    for tag, expect in (("match", True), ("blue", False)):
        c.append({"role": "critic", "case": f"critic_{tag}", "kind": "vlm",
                  "parts": [f"IMAGE 1 — LEFT = render, RIGHT = real photo, same object:", f[f"critic_{tag}"],
                            CRITIC_PROMPT.format(goal=goal)],
                  "keys": ["pass", "score"], "check": (lambda d, e=expect: d.get("pass") is e), "expect": f"pass={expect}"})
    c.append({"role": "agent", "case": "tool_from_text", "kind": "tool", "tools": [TOOL_DIMS],
              "parts": ["A desk was measured at 1.40 m wide, 0.70 m deep and 0.75 m high. Record it with the tool."],
              "check": lambda a: a.get("name", "").lower().startswith("desk") and abs(float(a["width_m"]) - 1.4) < 1e-6
              and abs(float(a["depth_m"]) - 0.7) < 1e-6 and abs(float(a["height_m"]) - 0.75) < 1e-6,
              "expect": "set_object_dimensions(desk, 1.40, 0.70, 0.75)", "tool": "set_object_dimensions",
              "required": ["name", "width_m", "depth_m", "height_m"]})
    c.append({"role": "agent", "case": "tool_from_image", "kind": "tool", "tools": [TOOL_ADD],
              "parts": ["Look at this object and add it to the room program with the tool.", f["ref_Refrigerator0"]],
              "check": lambda a: any(w in str(a.get("category", "")).lower() for w in ("fridge", "refrigerator"))
              and "white" in str(a.get("color", "")).lower(),
              "expect": "add_object(refrigerator, white)", "tool": "add_object", "required": ["category", "color"]})
    return c


def run_case(model: str, case: dict, ctx: RunContext, log) -> dict:
    base, key = vc.settings()
    body = {"model": model, "messages": [{"role": "user", "content": vc.build_content(case["parts"])}],
            "metadata": {"run_id": ctx.run_id, "stage": ctx.stage, "bench_case": case["case"]}}
    if case["kind"] == "vlm":
        body.update(max_tokens=2048)
        if model.startswith("or/"):
            body["reasoning"] = {"enabled": False}  # OpenRouter-only parameter, as those aliases were configured
    else:
        body.update(max_tokens=4000, tools=case["tools"], tool_choice="auto")
    started, t0 = utc_now(), time.monotonic()
    row = {"date": utc_now()[:10], "role": case["role"], "case": case["case"], "model": model, "expect": case["expect"]}
    try:
        status, headers, data = vc.urllib_transport(base + vc.ENDPOINT, body, key, 240)
    except Exception as e:  # noqa: BLE001
        status, headers, data = None, {}, {"error": {"message": f"{type(e).__name__}: {e}"}}
    row["seconds"] = round(time.monotonic() - t0, 2)
    row["http"] = status
    usage, text, err, finish, args = {}, "", None, None, None
    if status != 200 or not isinstance(data, dict) or "choices" not in data:
        err = (data.get("error", data) if isinstance(data, dict) else data)
        err = str(err.get("message", err) if isinstance(err, dict) else err)
    else:
        choice = data["choices"][0]; msg = choice.get("message") or {}
        finish, usage, text = choice.get("finish_reason"), data.get("usage") or {}, msg.get("content") or ""
        if case["kind"] == "tool":
            calls = msg.get("tool_calls") or []
            row["tool_called"] = int(bool(calls) and calls[0].get("function", {}).get("name") == case["tool"])
            try:
                args = json.loads(calls[0]["function"]["arguments"]) if calls else None
            except (json.JSONDecodeError, KeyError, TypeError):
                args = None
            row["args_valid"] = int(isinstance(args, dict) and all(k in args for k in case["required"]))
            try:
                row["correct"] = int(bool(row["args_valid"] and case["check"](args)))
            except Exception:  # noqa: BLE001
                row["correct"] = 0
            row["answer"] = json.dumps(args)[:200] if args is not None else (text[:200] or None)
        else:
            d = parse_json(text)
            row["json_valid"] = int(isinstance(d, dict))
            row["keys_ok"] = int(isinstance(d, dict) and all(k in d for k in case["keys"]))
            try:
                row["correct"] = int(bool(isinstance(d, dict) and case["check"](d)))
            except Exception:  # noqa: BLE001
                row["correct"] = 0
            row["answer"] = json.dumps(d)[:200] if d is not None else (text[:200] or f"(empty, finish={finish})")
    pts = ["tool_called", "args_valid", "correct"] if case["kind"] == "tool" else ["json_valid", "keys_ok", "correct"]
    row["score"] = sum(int(row.get(p) or 0) for p in pts)
    row["finish"] = finish
    row["in_tokens"] = usage.get("prompt_tokens")
    row["out_tokens"] = usage.get("completion_tokens")
    row["reasoning_tokens"] = (usage.get("completion_tokens_details") or {}).get("reasoning_tokens")
    row["cost_usd"] = usage.get("cost")
    row["error"] = vc.redact(err) if err else None
    vc._log(log, ctx, new_id("req"), case["role"], model, started, t0, "ok" if status == 200 and not err else "error",
            status, usage, data.get("provider") if isinstance(data, dict) else None, err, headers,
            response_id=data.get("id") if isinstance(data, dict) else None)
    return row


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", nargs="*", default=MODELS)
    ap.add_argument("--sleep", type=float, default=4.0)
    args = ap.parse_args()
    f = build_inputs()
    stamp = dt.date.today().isoformat()
    res = HERE / "results" / f"role_bench_{stamp}"
    res.mkdir(parents=True, exist_ok=True)
    run_id = "issue29-role-bench-" + dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    log = vc.RecordLog(res / "records.jsonl")
    ctx = RunContext(run_id=run_id, session_id=run_id, stage="benchmark", scan_id="backend/testdata")
    rows = []
    for model in args.models:
        for case in cases(f):
            row = run_case(model, case, ctx, log)
            rows.append(row)
            print(f"{model:26s} {case['case']:36s} score={row['score']}/3 http={row['http']} {row['seconds']:5}s "
                  f"| {str(row.get('answer') or row.get('error'))[:70]}")
            time.sleep(args.sleep)
    cols = ["date", "role", "case", "model", "expect", "score", "json_valid", "keys_ok", "tool_called", "args_valid",
            "correct", "http", "finish", "seconds", "in_tokens", "out_tokens", "reasoning_tokens", "cost_usd", "answer", "error"]
    with (res / "trials.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore"); w.writeheader(); w.writerows(rows)
    # summary per role and model
    summary: dict = {}
    for r in rows:
        s = summary.setdefault((r["role"], r["model"]), {"trials": 0, "points": 0, "max": 0, "failed_http": 0, "seconds": 0.0})
        s["trials"] += 1; s["points"] += r["score"]; s["max"] += 3; s["seconds"] += r["seconds"]
        s["failed_http"] += int(r["http"] != 200)
    lines = ["| role | model | score | trials | HTTP failures | avg s |", "|---|---|---|---|---|---|"]
    for (role, model), s in sorted(summary.items()):
        lines.append(f"| {role} | {model} | {s['points']}/{s['max']} | {s['trials']} | {s['failed_http']} | {s['seconds'] / s['trials']:.1f} |")
    (res / "summary.md").write_text(f"Run {run_id}\n\n" + "\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
