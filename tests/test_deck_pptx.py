import base64
import io
import zipfile
from urllib.parse import quote

from fastapi.testclient import TestClient
from figure_fixtures import png_bytes
from pptx import Presentation
from test_storage_artifact_exports import artifact_writer


def test_exports_retained_deck_as_editable_powerpoint(tmp_path, monkeypatch):
    from ultrakb.api import create_app

    root, _, _, save = artifact_writer(tmp_path)
    name = "季度复盘"
    picture = base64.b64encode(png_bytes()).decode()
    html = f"""
    <section class="slide active"><h1>季度复盘</h1>
      <p>完成 <strong>17</strong> 项。</p><ul><li>下一步</li></ul>
      <img src="data:image/png;base64,{picture}" alt="示意图">
    </section>
    <section class="slide"><h2>业务指标</h2>
      <table><tr><th>指标</th><th>结果</th></tr><tr><td>工单</td><td>17</td></tr></table>
      <script>runtime-only marker</script>
    </section>
    """
    assert save(f"output/decks/{name}/index.html", html.encode()).status == "saved"
    monkeypatch.setenv("ULTRAKB_KB_ROOT", str(root.parent))
    monkeypatch.setenv("ULTRAKB_API_TOKEN", "test-export-token")
    url = f"/api/v1/deck/{quote(name)}/pptx"
    with TestClient(create_app()) as client:
        assert client.get(url, params={"kb": root.name}).status_code == 401
        result = client.get(
            url, params={"kb": root.name}, headers={"Authorization": "Bearer test-export-token"}
        )
    assert result.status_code == 200, result.text
    assert result.headers["content-type"].endswith(".presentation")
    assert result.headers["content-disposition"].endswith(f"{quote(name)}.pptx")

    deck = Presentation(io.BytesIO(result.content))
    assert len(deck.slides) == 2
    assert deck.core_properties.title == name
    first, second = deck.slides
    text = "\n".join(shape.text for shape in first.shapes if shape.has_text_frame)
    assert "季度复盘" in text and "完成 17 项" in text and "下一步" in text
    assert any(hasattr(shape, "image") for shape in first.shapes)
    table = next(shape.table for shape in second.shapes if shape.has_table)
    assert table.cell(1, 1).text == "17"
    with zipfile.ZipFile(io.BytesIO(result.content)) as archive:
        assert b"runtime-only marker" not in archive.read("ppt/slides/slide2.xml")


def test_deck_without_slide_sections_reports_a_useful_export_error(tmp_path, monkeypatch):
    from ultrakb.api import create_app

    root, _, _, save = artifact_writer(tmp_path)
    assert save("output/decks/plain/index.html", b"<p>No slide sections</p>").status == "saved"
    monkeypatch.setenv("ULTRAKB_KB_ROOT", str(root.parent))
    monkeypatch.delenv("ULTRAKB_API_TOKEN", raising=False)
    with TestClient(create_app()) as client:
        response = client.get("/api/v1/deck/plain/pptx", params={"kb": root.name})
    assert response.status_code == 422
    assert "幻灯片" in response.json()["detail"]
