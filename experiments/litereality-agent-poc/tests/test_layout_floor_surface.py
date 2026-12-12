import pickle

from litereality_agent.pipeline.scene_init.layout import adapter, scene_data


def test_layout_uses_top_surface_of_roomplan_floor_slab(tmp_path, monkeypatch):
    points = [
        [0, 0, 0], [2, 0, 0], [2, 0, 2], [0, 0, 2],
        [0, -0.16, 0], [2, -0.16, 0], [2, -0.16, 2], [0, -0.16, 2],
    ]
    faces = [[0, 1, 2], [0, 2, 3], [4, 6, 5], [4, 7, 6]]
    with (tmp_path / "floor.pkl").open("wb") as handle:
        pickle.dump({"points": points, "faces": faces}, handle)
    with (tmp_path / "objects.pkl").open("wb") as handle:
        pickle.dump([], handle)

    monkeypatch.setattr(
        scene_data, "_build_from_scene_data",
        lambda *_args, **_kwargs: {"walls_org": {}, "floor_pkl": {}},
        raising=False,
    )

    shell = adapter.shell_from_scene_data(tmp_path)

    assert shell["floor_z"] == 0.0
    assert shell["ceiling_z"] == 2.5
