"""Small version-checked patches for the installed pin, applied after legacy migrations."""
from pathlib import Path


def install_hooks(package: Path):
    compile_dir = package / "room_ops/compile"
    (compile_dir / "preview_identity.py").write_bytes(Path(__file__).with_name("preview_identity.py").read_bytes())
    pipeline = package / "pipeline"
    author = pipeline / "realism_authoring"
    build = compile_dir / "build_from_room.py"
    stage = author / "author/__init__.py"
    review = author / "acceptance.py"
    publish = pipeline / "room_qc/publish/__init__.py"

    def patch(file, anchor, replacement):
        text = file.read_text(encoding="utf-8")
        if replacement in text:
            return
        if text.count(anchor) != 1:
            raise RuntimeError(f"Unexpected pinned boundary {file.name}: {anchor!r}")
        file.write_text(text.replace(anchor, replacement), encoding="utf-8")

    def before(file, anchor, code):
        indent = anchor[:len(anchor) - len(anchor.lstrip())]
        patch(file, anchor, indent + code.replace("\n", "\n" + indent) + "\n" + anchor)

    def capture(file, anchor, label, args="context.authored_room", after=False):
        indent = anchor[:len(anchor) - len(anchor.lstrip())]
        code = (f'{indent}from litereality_agent.room_twin_observer import observe\n'
                f'{indent}observe({label}, {args})')
        patch(file, anchor, anchor + "\n" + code if after else code + "\n" + anchor)

    (package / "room_twin_observer.py").write_text(
        'import os\n\ndef observe(*args, **kwargs):\n'
        '    if os.environ.get("LR_OBSERVE_SCENE"):\n'
        '        try:\n'
        '            from stage_capture import observe as capture\n'
        '            capture(*args, **kwargs)\n'
        '        except Exception as exc:\n'
        '            print(f"SPATIAL CAPTURE FAILED: {exc}", flush=True)\n', encoding="utf-8")

    # Upgrade existing installed hooks before applying the fresh-install anchors.
    old_call = "identity.inputs(obj_dir, texdir, name, is_proc, blender)"
    existing = build.read_text(encoding="utf-8")
    if old_call in existing:
        existing = existing.replace("key = " + old_call, "key = " + old_call[:-1] + ", output=out_glb)")
        existing = existing.replace("key != " + old_call, "key != " + old_call[:-1] + ", output=out_glb, candidate=candidate)")
        build.write_text(existing, encoding="utf-8")
    patch(build, "    if out_glb.exists() and not regenerate:", """    from litereality_agent.room_ops.compile import preview_identity as identity
    key = identity.inputs(obj_dir, texdir, name, is_proc, blender, output=out_glb)
    if not regenerate and identity.current(out_glb, key):""")
    patch(build, "            candidate.replace(out_glb)", """            if key != identity.inputs(obj_dir, texdir, name, is_proc, blender, output=out_glb, candidate=candidate):
                raise RuntimeError("Object inputs changed during Blender build")
            candidate.replace(out_glb)
            identity.save(out_glb, key)""")
    before(build, '    for a in manifest["assets"]:',
           'from litereality_agent.room_ops.compile.preview_identity import validate_assets\nvalidate_assets(manifest["assets"])')
    tex = compile_dir / "fetch_textures.py"
    before(tex, "        out = out_dir / fname",
           "from litereality_agent.room_ops.compile.preview_identity import asset_name\nasset_name(fname)")
    patch(tex, "    if dst.exists():", "    if dst.is_file() and md5 and hashlib.md5(dst.read_bytes()).hexdigest() == md5:")
    capture(stage, '    if not (context.seed_room / "Room.py").is_file():',
            '"seed"', "context.seed_room, context.seed_room.parent / 'room_preview'")
    capture(stage, "    args: list[object] = [", '"author.init"')
    capture(stage, '    if rc:', '"author.session.exit"')
    capture(stage, "        pass_rc, pass_log = run_module(", 'name + ".input"')
    capture(stage, "        if pass_rc:", 'name + (".failed" if pass_rc else ".output")')
    capture(review, '        rc, log = run_module(\n            context,\n            "litereality_agent.room_ops.compile.build_from_room",', 'f"review.{number}.input"')
    capture(review, '        report["round"] = number', 'f"review.{number}." + ("accepted" if report["accepted"] else "rejected")',
            "context.authored_room, preview, decision=report")
    capture(review, "            asyncio.run(", 'f"repair.{number}.input"')
    capture(review, '            report.update(accepted=False, status="needs_repair", error=str(exc))',
            'f"repair.{number}.failed"')
    capture(publish, "    collision_rc, collision_log = run_module(", '"publish.collision.input"')
    capture(publish, "    if collision_rc:", '"publish.collision.output"')
    capture(publish, "    if quality_rc:", '"publish.quality.output"')
    capture(publish, "    if bake_rc:", '"publish.bake.output"', "context.authored_room, context.preview_dir")
    capture(publish, '    acceptance.write_text(json.dumps(report, indent=2))',
            '"publish.accepted" if report.get("accepted") else "publish.rejected"',
            "context.authored_room, context.preview_dir, decision=report")
    capture(build, '    out_glb.unlink(missing_ok=True)', '"compile.input"', "roomdir")
    capture(build, '    size = console.human_bytes(out_glb.stat().st_size)\n    kind =', '"object.built"', "obj_dir, extra=out_glb")
    capture(build, '    if spatial.returncode or not evidence_path.is_file():',
            '"compile.failed" if spatial.returncode else "compile.output"', "roomdir, preview")
    before(build, '    spatial = subprocess.run([', 'evidence_path.unlink(missing_ok=True)')
    capture(build, '        if valid:\n            if key !=', '"object.proposal" if valid else "object.rejected"',
            "obj_dir, extra=candidate")
    refine = author / "author/refine_objects.py"
    before(refine, '    obj_dir = room / "Objects" / "Procedural" / name',
           "from litereality_agent.room_ops.compile.preview_identity import asset_name\nasset_name(name)")
    capture(refine, '    if not (obj_dir / "object.py").is_file():', '"refine.input." + name', "obj_dir")
    capture(refine, "    return name, res", '"refine.output." + name', "obj_dir")

    converge = pipeline / "scene_init/layout/converge.py"
    capture(converge, "            feedback.setdefault(oid, []).extend(decisions)",
            '"layout.proposed"', "shell=trial, decision=proposal")
    capture(converge, "                current = candidate", '"layout.accepted"', "shell=candidate")
    capture(converge, "                log.append(rejected)", '"layout.rejected"', "shell=candidate, decision=rejected")

    capture(converge, "    current, moves, log = repair(shell)", '"layout.input"', "shell=shell")
    capture(converge, "    invalid = fidelity_errors(current, baseline)\n    if invalid:",
            '"layout.deterministic"', "shell=current")
    capture(converge, "        moves = []\n        log.append({'action': 'fidelity_rejected', 'objects': invalid})",
            '"layout.fallback"', "shell=current")
    layout = pipeline / "scene_init/layout/stage.py"
    capture(layout, "        settled = check(repaired)", '"layout.output"', "shell=repaired")
    merge = pipeline / "scene_init/ingest/merge_boxes.py"
    before(merge, '    by = {o["object_type"]: o for o in objs}\n    merged:', """from litereality_agent.room_ops.compile.preview_identity import asset_name
ids = [asset_name(row["object_type"]).casefold() for row in objs]
members = [member for group in groups.values() for member in group]
if len(ids) != len(set(ids)) or len(members) != len(set(members)):
    raise ValueError("Ambiguous extraction or overlapping merge groups")
for name in groups:
    asset_name(name)""")
    extract = pipeline / "scene_init/ingest/extract/extract_scene.py"
    before(extract, '    shutil.copy2(root / "objects.pkl", root / "objects.extracted.pkl")',
           """prior = root / "objects.pre_layout.pkl"
if prior.exists():
    import uuid
    prior.rename(root / f"objects.pre_layout.{uuid.uuid4().hex}.pkl")""")
    patch(build, '        if args.regenerate or any(not (matdir / fn).exists() for fn in recipe):',
          """        from litereality_agent.room_ops.compile.preview_identity import asset_name
        for filename in recipe:
            asset_name(filename)
        if recipe:""")

    before(review, '            path = cache / "pairs" / row["name"]',
           """if row.get("name") not in {f"pair_{i:05d}.png" for i in numbers}:
    return None""")
    patch(review, '    if record.get("capture_identity") != _review_capture_identity(context.capture_dir, numbers):',
          """    if not all(type(number) is int and number >= 0 for number in numbers):
        return None
    if not record.get("capture_identity") or record["capture_identity"] != _review_capture_identity(context.capture_dir, numbers):""")
    capture(build, '        print(console.row("error", "assemble",', '"compile.assembly_failed"', "roomdir")
    capture(build, '        print(console.row("error", "Room.glb",', '"compile.missing_glb"', "roomdir")
