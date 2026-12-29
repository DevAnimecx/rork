from __future__ import annotations

import json
import zipfile
from pathlib import Path

from rork.colab_bundle import build_colab_bundle, notebook_dict
from rork.spec import load_project


def _fake_titles(project, tmp: Path, cfg) -> dict:
    tdir = tmp / "titles_src"
    manifest = {"version": 1, "fps": project.fps, "aspects": {}}
    for aspect in project.aspects:
        w, h = (project.width, project.height) if aspect == "16x9" else (project.height, project.width)
        shots = {}
        for shot in project.shots:
            sid = shot["id"]
            rel = f"{aspect}/{sid}__t.png"
            (tdir / aspect).mkdir(parents=True, exist_ok=True)
            (tdir / rel).write_bytes(b"\x89PNG\r\n\x1a\nfake-" + sid.encode())
            shots[sid] = [{"id": "t", "file": rel, "type": "text", "start": 0.0, "end": 2.0, "fade_in": 0.2, "fade_out": 0.0, "rise": 0}]
        manifest["aspects"][aspect] = {"width": w, "height": h, "shots": shots}
    (tdir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return {"dir": str(tdir), "manifest": manifest, "files": []}


def test_notebook_dict_is_one_code_cell(project):
    nb = notebook_dict(project, blender_url="https://example.com/blender.tar.xz", job_zip_name="aurora-headphones_job.zip")
    assert nb["nbformat"] == 4
    assert [c["cell_type"] for c in nb["cells"]] == ["markdown", "code"]
    code = "".join(nb["cells"][1]["source"])
    assert 'JOB_ZIP = "aurora-headphones_job.zip"' in code
    assert 'JOB_URL = ""' in code
    assert "https://example.com/blender.tar.xz" in code
    assert 'drive.mount("/content/drive")' in code
    assert "run_job.py" in code
    assert '"--device", "gpu"' in code
    # source lines must round-trip through JSON
    assert json.loads(json.dumps(nb))["cells"][1]["source"][-1].endswith("\n")
    # without a job_url the markdown still asks for a manual upload
    md = "".join(nb["cells"][0]["source"])
    assert "Upload `aurora-headphones_job.zip`" in md


def test_notebook_dict_auto_downloads_bundle_when_job_url_set(project):
    url = "https://github.com/DevAnimecx/rork/releases/latest/download/aurora-headphones_job.zip"
    nb = notebook_dict(
        project, blender_url="https://example.com/blender.tar.xz",
        job_zip_name="aurora-headphones_job.zip", job_url=url,
    )
    code = "".join(nb["cells"][1]["source"])
    md = "".join(nb["cells"][0]["source"])
    assert f'JOB_URL = "{url}"' in code
    assert "if zip_path is None and JOB_URL:" in code
    assert "urllib.request.urlretrieve(JOB_URL, zip_path)" in code
    assert "downloads the job bundle" in md
    assert "Upload `aurora-headphones_job.zip`" not in md
    # a bare URL still works: the download happens only after local candidates miss
    assert code.index("zip_path = next(") < code.index("urlretrieve(JOB_URL")


def test_build_colab_bundle_from_tmp_workspace(tmp_workspace):
    root, cfg = tmp_workspace
    p = load_project(cfg, "aurora-headphones")
    assets = {"conditioned": str(root / "fake_conditioned.glb")}
    (root / "fake_conditioned.glb").write_bytes(b"glTF" + b"\x00" * 64)
    wav = root / "score.wav"
    wav.write_bytes(b"RIFF" + b"\x00" * 64)
    titles = _fake_titles(p, root, cfg)
    res = build_colab_bundle(
        p, assets=assets,
        audio={"wav": str(wav), "meta": None},
        titles=titles,
    )
    zip_path = Path(res["zip"])
    assert zip_path.exists() and zip_path.parent == root / "colab"
    assert res["zip_bytes"] == zip_path.stat().st_size
    nb_path = Path(res["notebook"])
    assert nb_path.exists() and nb_path.name == "Rork_Aurora_Colab.ipynb"
    nb = json.loads(nb_path.read_text(encoding="utf-8"))
    assert nb["nbformat"] == 4

    with zipfile.ZipFile(zip_path) as zf:
        names = set(zf.namelist())
        for required in (
            "job.json", "README.txt", "checksums.json", "assets/conditioned.glb",
            "audio/score.wav", "titles/manifest.json", "titles/16x9/reveal__t.png",
            "shots/reveal.json", "shots/detail.json", "shots/orbit.json", "shots/signature.json",
            "rork/__init__.py", "rork/util.py", "rork/post.py", "rork/master.py",
            "rork/run_job.py", "rork/blender_scene.py",
        ):
            assert required in names, f"missing from zip: {required}"
        job = json.loads(zf.read("job.json"))
        assert job["project"] == "aurora-headphones"
        assert job["frames"] == 240 and job["fps"] == 24 and job["duration"] == 10.0
        assert job["aspects"] == ["16x9", "9x16"]
        assert job["master_dims"] == {"16x9": [1920, 1080], "9x16": [1080, 1920]}
        assert [s["start_frame"] for s in job["shots"]] == [0, 60, 120, 180]
        assert [s["frames"] for s in job["shots"]] == [60, 60, 60, 60]
        assert job["render"]["samples"] == 96
        assert job["master"]["crf"] == 16 and job["master"]["preset"] == "slow"
        assert job["poster"]["shot"] == "signature" and job["poster"]["global_frame"] == 214
        assert job["shots"][0]["crop_focus"] == 0.535
        assert "16x9" in job["shots"][0]["overlays"]
        # final shot JSON references bundle-relative paths
        reveal = json.loads(zf.read("shots/reveal.json"))
        assert reveal["asset"] == "../assets/conditioned.glb"
        assert reveal["out_dir"] == "../render/reveal/raw"
        assert reveal["width"] == 1920 and reveal["height"] == 1080 and reveal["frame_count"] == 60
        assert reveal["view_transform"] == "AgX"
        assert reveal["world"]["strength"] == 0.38
        # checksums cover the inputs
        checks = json.loads(zf.read("checksums.json"))
        assert {"job.json", "assets/conditioned.glb", "audio/score.wav", "titles/manifest.json", "shots/reveal.json"} <= set(checks)
        # every file is BOM-free where it matters
        assert not zf.read("rork/post.py").startswith(b"\xef\xbb\xbf")
    # runtime modules bundled into the zip must be standalone: no workspace-only imports
    src_dir = Path(__file__).resolve().parents[1] / "src" / "rork"
    for name in ("run_job.py", "post.py", "master.py", "util.py", "blender_scene.py"):
        src = (src_dir / name).read_text(encoding="utf-8")
        assert "import yaml" not in src, name
        for forbidden in ("from .spec", "from .pipeline", "from .feel", "from .config", "from .titles", "from .engines"):
            assert forbidden not in src, (name, forbidden)
        if name != "blender_scene.py":
            assert not (src_dir / name).read_bytes().startswith(b"\xef\xbb\xbf")


def test_run_job_parsing_and_frame_counting(tmp_path: Path):
    from rork import run_job

    defaults = run_job.parse_args([])
    assert defaults.device == "auto" and defaults.force is False and defaults.shots is None
    assert defaults.ffmpeg is None and defaults.ffprobe is None
    custom = run_job.parse_args([
        "--job", "x/job.json", "--blender", "/opt/blender", "--device", "gpu", "--work", "w",
        "--out", "o", "--force", "--shots", "reveal,orbit", "--skip-master",
        "--ffmpeg", "/usr/bin/ffmpeg", "--ffprobe", "/usr/bin/ffprobe",
    ])
    assert custom.device == "gpu" and custom.force is True and custom.shots == "reveal,orbit"
    assert custom.skip_master is True and custom.ffmpeg == "/usr/bin/ffmpeg"
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "f_0000.png").write_bytes(b"x" * 5000)
    (raw / "f_0001.png").write_bytes(b"x" * 100)   # too small → ignored
    (raw / "f_0002.png").write_bytes(b"x" * 5000)
    assert run_job._count_frames(raw, "f_", 4) == 2
    root = Path(__file__).resolve().parents[1]
    ff = root / "tools" / "bin" / "ffmpeg.exe"
    if ff.exists():
        exe = run_job._find_exe("ffmpeg", str(ff))
        assert Path(exe).name.lower() == "ffmpeg.exe"
        probe = run_job._find_exe("ffprobe", str(ff.with_name("ffprobe.exe")))
        assert Path(probe).name.lower() == "ffprobe.exe"
