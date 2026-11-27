from pathlib import Path

import orjson
import pytest
from PIL import Image

from visverity.dataset.domain import DatasetQuery
from visverity.exporters.voc import VocExportWorker
from visverity.importers.voc import VocImportWorker
from visverity.projects.project import Project


def _run(worker):
    results, errors = [], []
    worker.finished.connect(results.append)
    worker.failed.connect(errors.append)
    worker.run()
    return results, errors


def _dataset(root: Path) -> None:
    (root / "JPEGImages").mkdir(parents=True)
    (root / "Annotations").mkdir()
    (root / "ImageSets" / "Main").mkdir(parents=True)
    Image.new("RGB", (10, 8)).save(root / "JPEGImages" / "cat.png")
    Image.new("RGB", (3, 4)).save(root / "JPEGImages" / "empty.png")
    (root / "Annotations" / "cat.xml").write_text(
        """<annotation><folder>JPEGImages</folder><filename>cat.png</filename>
        <source><database>Unknown</database></source>
        <size><width>10</width><height>8</height><depth>3</depth></size>
        <segmented>0</segmented><object><name>cat</name><pose>Unspecified</pose>
        <truncated>0</truncated><difficult>0</difficult>
        <bndbox><xmin>1</xmin><ymin>2</ymin><xmax>10</xmax><ymax>8</ymax></bndbox>
        </object></annotation>""",
        encoding="utf-8",
    )
    (root / "Annotations" / "empty.xml").write_text(
        "<annotation><filename>empty.png</filename>"
        "<size><width>3</width><height>4</height><depth>3</depth></size>"
        "</annotation>",
        encoding="utf-8",
    )
    (root / "ImageSets" / "Main" / "train.txt").write_text("cat\n", encoding="utf-8")
    (root / "ImageSets" / "Main" / "test.txt").write_text("empty\n", encoding="utf-8")


def test_round_trip_index_splits_classes_and_ids(tmp_path: Path) -> None:
    source = tmp_path / "source"
    _dataset(source)
    project = Project.create(tmp_path / "project")
    index = project.get_index()
    index.upsert_class(class_id=42, name="cat", color="#abcdef")
    index.upsert_class(class_id=77, name="unused", color=None)
    index.close()
    result, errors = _run(VocImportWorker(project.path, source))
    assert not errors
    assert {item["id"] for item in result[0]["classes"]} == {42, 77}
    project.save_classes(result[0]["classes"])
    annotation = project.annotation_path_for_image(
        project.media_dir / "source" / "cat.png"
    )
    record = orjson.loads(annotation.read_bytes())
    assert record["class_id"] == 42
    assert record["bbox"] == [0, 1, 10, 7]
    record["id"] = "object-a"
    record["bbox"] = [0.25, 1.5, 9.5, 6.25]
    record["area"] = 9.5 * 6.25
    annotation.write_bytes(orjson.dumps(record) + b"\n")
    project.archive_project_index()
    project.rehydrate_project_index()
    index = project.get_index()
    assert sorted(
        row[0]
        for row in index._get_connection().execute("SELECT split FROM dataset_splits")
    ) == ["test", "train"]
    index.close()
    output = tmp_path / "export"
    result, errors = _run(VocExportWorker(project.path, output))
    assert not errors
    assert result[0]["exported_images"] == 2
    assert result[0]["exported_annotations"] == 1
    assert not (output / "ImageSets" / "Main" / "val.txt").exists()
    assert "<xmin>1</xmin>" in (output / "Annotations" / "cat.xml").read_text()
    target = Project.create(tmp_path / "target")
    result, errors = _run(VocImportWorker(target.path, output))
    assert not errors
    assert {item["id"] for item in result[0]["classes"]} == {42, 77}
    imported = target.annotation_path_for_image(target.media_dir / "export" / "cat.png")
    restored = orjson.loads(imported.read_bytes())
    assert restored["id"] == "object-a"
    assert restored["bbox"] == [0.25, 1.5, 9.5, 6.25]
    assert restored["area"] == 9.5 * 6.25
    index = target.get_index()
    assert len(index.query_media(DatasetQuery(search_text="cat"))) == 1
    assert sorted(
        row[0]
        for row in index._get_connection().execute("SELECT split FROM dataset_splits")
    ) == ["test", "train"]
    index.close()


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ("<xmin>1</xmin>", "<xmin>0</xmin>", "bounds"),
        ("<width>10</width>", "<width>11</width>", "dimensions"),
        ("cat.png", "../cat.png", "filename"),
        ("<difficult>0</difficult>", "<difficult>1</difficult>", "difficult"),
        ("<pose>Unspecified</pose>", "<pose>Left</pose>", "pose"),
        ("</annotation>", "<unknown>1</unknown></annotation>", "unsupported"),
    ],
)
def test_invalid_voc_rejected_without_project_changes(
    tmp_path: Path, old: str, new: str, message: str
) -> None:
    source = tmp_path / "source"
    _dataset(source)
    xml = source / "Annotations" / "cat.xml"
    xml.write_text(xml.read_text().replace(old, new))
    project = Project.create(tmp_path / "project")
    result, errors = _run(VocImportWorker(project.path, source))
    assert not result and message in errors[0]
    index = project.get_index()
    assert index.total_media() == 0
    index.close()
    assert not (project.media_dir / "source").exists()


def test_export_rejects_unrepresentable_before_creating_output(tmp_path: Path) -> None:
    source = tmp_path / "source"
    _dataset(source)
    project = Project.create(tmp_path / "project")
    assert not _run(VocImportWorker(project.path, source))[1]
    annotation = project.annotation_path_for_image(
        project.media_dir / "source" / "cat.png"
    )
    payload = orjson.loads(annotation.read_bytes())
    payload["score"] = 0.9
    annotation.write_bytes(orjson.dumps(payload) + b"\n")
    output = tmp_path / "output"
    result, errors = _run(VocExportWorker(project.path, output))
    assert not result and "unsupported metadata" in errors[0]
    assert not output.exists()
    payload.pop("score")
    payload["bbox"] = [-0.5, 0, 2, 2]
    annotation.write_bytes(orjson.dumps(payload) + b"\n")
    assert "bounds" in _run(VocExportWorker(project.path, output))[1][0]
    assert not output.exists()


def test_no_overwrites_and_conflicting_class_mapping(tmp_path: Path) -> None:
    source = tmp_path / "source"
    _dataset(source)
    project = Project.create(tmp_path / "project")
    assert not _run(VocImportWorker(project.path, source))[1]
    annotation = project.annotation_path_for_image(
        project.media_dir / "source" / "cat.png"
    )
    original = annotation.read_bytes()
    assert "already exists" in _run(VocImportWorker(project.path, source))[1][0]
    assert annotation.read_bytes() == original
    output = tmp_path / "output"
    output.mkdir()
    (output / "keep").write_text("safe")
    assert "already exists" in _run(VocExportWorker(project.path, output))[1][0]
    assert (output / "keep").read_text() == "safe"
    output2 = tmp_path / "output2"
    assert not _run(VocExportWorker(project.path, output2))[1]
    other = Project.create(tmp_path / "other")
    other.save_classes([{"id": 99, "name": "cat"}])
    assert "mapping conflict" in _run(VocImportWorker(other.path, output2))[1][0]


def test_committed_files_survive_staging_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "source"
    _dataset(source)
    project = Project.create(tmp_path / "project")
    worker = VocImportWorker(project.path, source)

    def fail(*args, **kwargs):
        raise RuntimeError("archive failed")

    monkeypatch.setattr(worker, "_complete_import", fail)
    assert "archive failed" in _run(worker)[1][0]
    assert (project.media_dir / "source" / "cat.png").exists()
    assert project.annotation_path_for_image(
        project.media_dir / "source" / "cat.png"
    ).exists()
    index = project.get_index()
    assert index.total_media() == 2
    index.close()


def test_empty_dataset_round_trip(tmp_path: Path) -> None:
    source = tmp_path / "empty"
    (source / "JPEGImages").mkdir(parents=True)
    (source / "Annotations").mkdir()
    project = Project.create(tmp_path / "project")
    results, errors = _run(VocImportWorker(project.path, source))
    assert not errors and results[0]["imported_count"] == 0
    results, errors = _run(VocExportWorker(project.path, tmp_path / "output"))
    assert not errors and results[0]["exported_images"] == 0
    target = Project.create(tmp_path / "target")
    assert not _run(VocImportWorker(target.path, tmp_path / "output"))[1]


def test_rejects_entities_splits_and_escaped_images(tmp_path: Path) -> None:
    source = tmp_path / "source"
    _dataset(source)
    xml = source / "Annotations" / "cat.xml"
    original = xml.read_text()
    project = Project.create(tmp_path / "project")
    xml.write_text('<!DOCTYPE annotation [<!ENTITY x "x">]>' + original)
    assert "DTD" in _run(VocImportWorker(project.path, source))[1][0]
    xml.write_text(original)
    split = source / "ImageSets" / "Main" / "train.txt"
    split.write_text("../outside\n")
    assert "Unsafe" in _run(VocImportWorker(project.path, source))[1][0]
    split.write_text("cat\n")
    external = tmp_path / "external.png"
    Image.new("RGB", (10, 8)).save(external)
    (source / "JPEGImages" / "cat.png").unlink()
    (source / "JPEGImages" / "cat.png").symlink_to(external)
    assert "outside" in _run(VocImportWorker(project.path, source))[1][0]


def test_missing_annotation_is_rejected(tmp_path: Path) -> None:
    source = tmp_path / "source"
    _dataset(source)
    (source / "Annotations" / "empty.xml").unlink()
    project = Project.create(tmp_path / "project")
    assert "Missing VOC XML" in _run(VocImportWorker(project.path, source))[1][0]


def test_export_requires_confirmed_negative_and_annotation_file(tmp_path: Path) -> None:
    source = tmp_path / "source"
    _dataset(source)
    project = Project.create(tmp_path / "project")
    assert not _run(VocImportWorker(project.path, source))[1]
    index = project.get_index()
    empty = index.find_media_by_rel_path("media/source/empty.png")
    cat = index.find_media_by_rel_path("media/source/cat.png")
    assert empty and cat and empty.status == "done"
    index.set_annotation_state(
        empty.id, status="unstarted", has_annotations=False, object_count=0
    )
    index.set_annotation_state(
        cat.id, status="unstarted", has_annotations=True, object_count=1
    )
    index.close()
    output = tmp_path / "out"
    assert "not marked done" in _run(VocExportWorker(project.path, output))[1][0]
    index = project.get_index()
    index.set_annotation_state(
        empty.id, status="done", has_annotations=False, object_count=0
    )
    index.close()
    assert not _run(VocExportWorker(project.path, output))[1]
    annotation = project.annotation_path_for_image(
        project.media_dir / "source" / "empty.png"
    )
    annotation.unlink()
    output2 = tmp_path / "out2"
    assert (
        "missing annotation file" in _run(VocExportWorker(project.path, output2))[1][0]
    )
    assert not output2.exists()


def test_sidecar_rejects_whitespace_id_and_changed_box(tmp_path: Path) -> None:
    source = tmp_path / "source"
    _dataset(source)
    project = Project.create(tmp_path / "project")
    assert not _run(VocImportWorker(project.path, source))[1]
    output = tmp_path / "out"
    assert not _run(VocExportWorker(project.path, output))[1]
    sidecar = output / "visverity.json"
    payload = orjson.loads(sidecar.read_bytes())
    payload["annotation_ids"]["cat"] = ["  "]
    sidecar.write_bytes(orjson.dumps(payload))
    target = Project.create(tmp_path / "target")
    assert "annotation IDs" in _run(VocImportWorker(target.path, output))[1][0]
    payload["annotation_ids"]["cat"] = [1]
    payload["annotation_boxes"]["cat"] = [[2, 1, 2, 2]]
    sidecar.write_bytes(orjson.dumps(payload))
    assert "does not match XML" in _run(VocImportWorker(target.path, output))[1][0]


def test_export_duplicate_image_stems_and_non_bbox(tmp_path: Path) -> None:
    source = tmp_path / "source"
    _dataset(source)
    project = Project.create(tmp_path / "project")
    assert not _run(VocImportWorker(project.path, source))[1]
    image = project.media_dir / "another" / "cat.jpg"
    image.parent.mkdir()
    Image.new("RGB", (10, 8)).save(image)
    index = project.get_index()
    index.upsert_media(
        rel_path=image.relative_to(project.path).as_posix(), width=10, height=8
    )
    index.close()
    output = tmp_path / "out"
    assert "collision" in _run(VocExportWorker(project.path, output))[1][0]
    assert not output.exists()
    image.unlink()
    index = project.get_index()
    index._get_connection().execute(
        "DELETE FROM media WHERE rel_path = ?",
        (image.relative_to(project.path).as_posix(),),
    )
    index.close()
    annotation = project.annotation_path_for_image(
        project.media_dir / "source" / "cat.png"
    )
    annotation.write_bytes(
        orjson.dumps({"annotation_type": "caption", "id": 1, "caption": "test"}) + b"\n"
    )
    assert "bounding boxes only" in _run(VocExportWorker(project.path, output))[1][0]
    assert not output.exists()
