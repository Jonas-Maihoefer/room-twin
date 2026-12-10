def test_layout_repair_is_clamped_inside_existing_horizontal_fidelity_limit():
    from litereality_agent.pipeline.scene_init.layout.converge import _room_twin_clamp_fidelity

    baseline = {"objects": {"Storage0": {"center": [0.0, 0.0, -0.5]}}}
    candidate = {"objects": {"Storage0": {"center": [0.6008, 0.0, -0.5]}}}

    result = _room_twin_clamp_fidelity(candidate, baseline)

    assert result["objects"]["Storage0"]["center"] == [0.59, 0.0, -0.5]
