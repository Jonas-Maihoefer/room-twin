import json
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage

from lr_deepagents.capability_tools import make_capability_tools
from lr_deepagents.execution import DockerExecution
from lr_deepagents.events import ToolResultBlock
from lr_deepagents.harness import DeepAgentsHarness
from lr_deepagents.sandbox import PathPolicy
from .test_harness import Fake, Spec, aufruf, sammle


class FakeResult:
    def __init__(self, output=None, error=None):
        self.output, self.error = output, error

    def is_success(self):
        return self.error is None

    def to_dict(self):
        return {"error": self.error} if self.error else {"result": self.output}


class FakeInvocation:
    def __init__(self, params, verhalten):
        self.params, self.verhalten, self.scene = params, verhalten, None

    def bind(self, scene_path, ctx):
        self.scene = scene_path

    async def execute(self):
        if self.verhalten == "crash":
            raise RuntimeError("blender kaputt")
        if self.verhalten == "fail":
            return FakeResult(error="kein Bild")
        return FakeResult(output={"echo": self.params, "scene": self.scene})


class FakeDecl:
    def __init__(self, name, verhalten="ok"):
        self.name, self.verhalten = name, verhalten
        self.schema = {"type": "function", "function": {
            "name": name, "description": f"{name} tool",
            "parameters": {"type": "object", "properties": {"views": {"type": "integer"}},
                           "required": [], "additionalProperties": False}}}


class FakeRegistry:
    def __init__(self, *decls):
        self.tools = {d.name: d for d in decls}

    def get_tool(self, name):
        return self.tools.get(name)

    async def build_invocation(self, name, params):
        d = self.tools.get(name)
        return FakeInvocation(params, d.verhalten) if d else None


def test_name_description_and_schema_come_from_registry(tmp_path):
    (t,) = make_capability_tools(FakeRegistry(FakeDecl("render")), ["render"], tmp_path)
    assert t.name == "mcp__cap__render" and t.description == "render tool"
    assert "views" in t.args


def test_unknown_tool_name_fails_early(tmp_path):
    with pytest.raises(KeyError):
        make_capability_tools(FakeRegistry(), ["nope"], tmp_path)


async def test_success_returns_json_and_binds_scene(tmp_path):
    (t,) = make_capability_tools(FakeRegistry(FakeDecl("render")), ["render"], tmp_path)
    out = json.loads(await t.ainvoke({"views": 4}))
    assert out["result"]["echo"] == {"views": 4} and out["result"]["scene"] == str(tmp_path)


async def test_failure_and_crash_become_error_text(tmp_path):
    reg = FakeRegistry(FakeDecl("a", "fail"), FakeDecl("b", "crash"))
    a, b = make_capability_tools(reg, ["a", "b"], tmp_path)
    assert (await a.ainvoke({})).startswith("Error:")
    assert "blender kaputt" in await b.ainvoke({})


async def test_procedural_material_paths_are_staged_for_docker_scripts(tmp_path):
    job = tmp_path / "job output" / "objects" / "door"
    materials = job / "materials"
    materials.mkdir(parents=True)
    originals = {}
    for kind in ("diff", "rough", "normal"):
        path = materials / f"oak_{kind}.jpg"
        path.write_bytes(kind.encode())
        originals[kind] = str(path)

    class MaterialRegistry(FakeRegistry):
        async def build_invocation(self, name, params):
            class MaterialInvocation(FakeInvocation):
                async def execute(self):
                    return FakeResult(output={
                        "files": originals,
                        "images": {"oak diffuse": originals["diff"]},
                        "usage": "Room.py material instructions",
                    })
            return MaterialInvocation(params, "ok")

    execution = DockerExecution(PathPolicy(job), ())
    (fetch,) = make_capability_tools(
        MaterialRegistry(FakeDecl("fetch_material")), ["fetch_material"], job, execution=execution
    )
    response = json.loads(await fetch.ainvoke({}))
    maps = response["result"]["files"]

    assert set(maps) == {"diff", "rough", "normal"}
    assert all(path.startswith("/workspace/textures/") for path in maps.values())
    assert (job / "textures" / "oak_diff.jpg").read_bytes() == b"diff"
    assert response["result"]["images"]["oak diffuse"] == maps["diff"]
    assert "textures/<filename>" in response["result"]["usage"]

    # This is the exact path a generated Blender script uses inside the /workspace bind mount.
    command = f"python3 -c \"from pathlib import Path; print(Path('{maps['diff']}').read_bytes())\""
    argv = execution.command_argv("job", "/workspace", command)
    assert any("source=" + str(job.resolve()) + ",target=/workspace" in item for item in argv)
    assert argv[-1] == command


async def test_harness_exposes_and_runs_capability_tool(tmp_path):
    reg = FakeRegistry(FakeDecl("render"))
    modell = Fake(messages=iter([aufruf("mcp__cap__render", {"views": 2}, "c1"), AIMessage(content="ende")]))
    h = DeepAgentsHarness(lambda spec: modell, registry_factory=lambda: reg)
    out = await sammle(h, Spec(cwd=tmp_path, capability_tools=("render",)))
    assert "mcp__cap__render" in modell.gesehen[0]
    r = [b for m in out[:-1] for b in m.content if isinstance(b, ToolResultBlock)][0]
    assert not r.is_error and json.loads(r.content)["result"]["echo"] == {"views": 2}
