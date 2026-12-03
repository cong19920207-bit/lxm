"""STEP-001 的离线协议样本。httpx.MockTransport 截住所有提交和任务查询。"""

import json
import sys
from io import BytesIO

import httpx
import pytest
from PIL import Image

from scripts import probe_feed_seedream as probe


@pytest.mark.parametrize("count", range(5))
@pytest.mark.parametrize("subject", ("env", "person"))
def test_preview_routes_by_count_and_only_people_use_reference(subject, count, monkeypatch, capsys):
    def unexpected_http(*args, **kwargs):
        pytest.fail("预览触发了外部请求")

    monkeypatch.setattr(httpx.Client, "request", unexpected_http)
    monkeypatch.setattr(sys, "argv", ["probe_feed_seedream", "preview", subject, str(count)])
    probe.main()
    request = json.loads(capsys.readouterr().out)
    if count == 0:
        assert request is None
        return
    assert request["api"] == "ark.image_generation"
    params = request["maas_params"]
    fields = {"model", "prompt", "size", "response_format", "watermark"}
    assert params["watermark"] is False
    assert params["response_format"] == "url"
    assert len([line for line in params["prompt"].splitlines() if line.startswith("第 ")]) == count
    if count == 1:
        assert (params["model"], params["size"]) == ("doubao-seedream-5-5-261028", "864x1152")
    else:
        fields.update(("sequential_image_generation", "sequential_image_generation_options"))
        assert params["model"] == "doubao-seedream-4-0-20260415"
        assert params["size"] == "1728x2304"
        assert params["sequential_image_generation"] == "auto"
        assert params["sequential_image_generation_options"] == {"max_images": count}
        assert f"生成 {count} 张分别返回的独立画面" in params["prompt"]
    if subject == "person":
        fields.add("image")
        assert params["image"] == "https://pj4-test.oss-cn-hangzhou.aliyuncs.com/base/frontend/static/images/avatar/character-ref/base.png"
    assert set(params) == fields


def test_one_group_submission_survives_restart_and_records_ordered_results(tmp_path):
    sample = tmp_path / "group"
    requests = []
    statuses = iter(("running", "completed"))
    signed = "https://sample.tos-cn-beijing.volces.com/frame.jpg?X-Tos-Signature=private-query"
    frame = BytesIO()
    Image.new("RGB", (8, 6)).save(frame, format="JPEG")
    downloads = []

    def read_frame(request):
        assert "authorization" not in request.headers
        downloads.append((request.method, str(request.url)))
        return httpx.Response(200, content=frame.getvalue())

    def respond(request):
        requests.append((request.method, request.url.path))
        assert request.headers["authorization"] == "Bearer test-private-key"
        if request.method == "POST":
            payload = json.loads(request.content)
            assert payload["maas_params"]["watermark"] is False
            assert "watermark" not in payload
            assert len(payload["client_token"]) <= 64
            assert payload["client_token"] == json.loads((sample / "request.json").read_text())["body"]["client_token"]
            assert payload["maas_params"]["sequential_image_generation_options"] == {"max_images": 2}
            return httpx.Response(200, json={"success": True, "task_id": "amk-123", "request_id": "post-id"})
        status = next(statuses)
        reply = {"success": True, "task_id": "amk-123", "status": status}
        if status == "completed":
            reply["result"] = {"api": "ark.image_generation", "maas_result": {
                "model": "doubao-seedream-4-0-20260415",
                "data": [{"url": signed, "size": "1728x2304"},
                         {"error": {"code": "ItemFailure", "message": f"获取失败 {signed}"}}],
                "usage": {"generated_images": 1, "total_tokens": 2048},
            }}
        return httpx.Response(200, json=reply)

    options = {"transport": httpx.MockTransport(respond), "base_url": probe.HOST,
               "headers": {"Authorization": "Bearer test-private-key"}}
    with httpx.Client(**options) as client:
        assert probe.submit(client, sample, probe.sample_request("person", 2))["body"]["task_id"] == "amk-123"
        with pytest.raises(FileExistsError):
            probe.submit(client, sample, probe.sample_request("person", 2))
    with (httpx.Client(**options) as recovered,
          httpx.Client(transport=httpx.MockTransport(read_frame)) as media):
        assert probe.query(recovered, sample, media=media)["body"]["status"] == "running"
        assert downloads == []
        terminal = probe.query(recovered, sample, media=media)
        assert terminal["sample_counts"] == {"target": 2, "returned": 2, "successful": 1}
        final = terminal["body"]["result"]["maas_result"]
    assert requests == [("POST", "/api/v1/tools/call-maas-proxy"),
                        ("GET", "/api/v1/tasks/amk-123"), ("GET", "/api/v1/tasks/amk-123")]
    assert downloads == [("GET", signed)]
    assert final["data"][0]["url"] == signed.split("?")[0]
    assert [f["position"] for f in terminal["files"]] == [1]
    assert (sample / terminal["files"][0]["file"]).read_bytes() == frame.getvalue()
    assert final["data"][1]["error"]["code"] == "ItemFailure"
    assert final["usage"] == {"generated_images": 1, "total_tokens": 2048}
    records = " ".join(p.read_text() for p in sample.glob("*.json"))
    assert "private-query" not in records and "test-private-key" not in records


def test_success_checks_model_alias_quantity_and_item_shape():
    params = probe.sample_request("env", 2)["maas_params"]
    item = {"url": "https://sample.invalid/frame.jpg"}
    result = {"maas_result": {"model": "doubao-seedream-4-0-260415", "data": [item]}}
    assert probe.assess_images(params, result) == {"sample_counts": {"target": 2, "returned": 1, "successful": 1}}
    assert probe.assess_images(probe.sample_request("env", 1)["maas_params"], result) == {"invalid_response": "model_mismatch"}
    result["maas_result"]["data"] = [item] * 3
    assert probe.assess_images(params, result)["invalid_response"] == "too_many_items"
    result["maas_result"]["data"] = [{}]
    assert probe.assess_images(params, result) == {"invalid_response": "missing_image_url"}


def test_ark_direct_uses_one_post_and_downloads_without_credentials(tmp_path):
    directory = tmp_path / "group-direct"
    image_bytes = BytesIO()
    Image.new("RGB", (8, 6)).save(image_bytes, format="PNG")
    payload = probe.sample_request("env", 2)
    returned = [
        {"url": f"https://test.tos-cn-beijing.volces.com/{i}.png?X-Tos-Signature=private", "size": "8x6"}
        for i in (1, 2)
    ]
    posts, downloads = [], []

    def ark(request):
        assert str(request.url) == "https://ark.cn-beijing.volces.com/api/v3/images/generations"
        assert request.headers["authorization"] == "Bearer test-ark-key"
        assert json.loads(request.content) == payload["maas_params"]
        assert json.loads(request.content)["watermark"] is False
        posts.append(request.method)
        return httpx.Response(200, headers={"x-request-id": "log-id"}, json={
            "model": "doubao-seedream-4-0-20260415", "data": returned, "usage": {"generated_images": 2}})

    def cdn(request):
        assert "authorization" not in request.headers
        downloads.append(request.url.path)
        if len(downloads) == 1:
            return httpx.Response(503)
        return httpx.Response(200, content=image_bytes.getvalue())

    with (httpx.Client(transport=httpx.MockTransport(ark), headers={"Authorization": "Bearer test-ark-key"}) as client,
          httpx.Client(transport=httpx.MockTransport(cdn)) as media):
        receipt = probe.direct_ark(client, media, directory, payload)
        with pytest.raises(FileExistsError):
            probe.direct_ark(client, media, directory, payload)
    assert posts == ["POST"] and downloads == ["/1.png", "/1.png", "/2.png"]
    assert receipt["request_id"] == "log-id" and "task_id" not in receipt["body"]
    assert receipt["sample_counts"] == {"target": 2, "returned": 2, "successful": 2}
    assert [(directory / f["file"]).read_bytes() for f in receipt["files"]] == [image_bytes.getvalue()] * 2
    for file in directory.glob("*.json"):
        assert "test-ark-key" not in file.read_text() and "private" not in file.read_text()


@pytest.mark.parametrize("response", ["timeout", "missing_task", "rejected"])
def test_ambiguous_or_rejected_submission_stays_single(tmp_path, response):
    def respond(request):
        assert request.method == "POST"
        if response == "timeout":
            raise httpx.ReadTimeout("uncertain")
        if response == "missing_task":
            return httpx.Response(200, json={"success": True, "request_id": "not-a-task"})
        return httpx.Response(403, json={"success": False, "error": {"code": "Denied"}})

    with httpx.Client(base_url=probe.HOST, transport=httpx.MockTransport(respond)) as client:
        sample = tmp_path / "single"
        request = probe.sample_request("env", 1)
        probe.submit(client, sample, request)
        with pytest.raises(ValueError, match="task_id"):
            probe.query(client, sample)
        with pytest.raises(FileExistsError):
            probe.submit(client, sample, request)
