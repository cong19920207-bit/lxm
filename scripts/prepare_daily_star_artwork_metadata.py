"""给项目已定稿的 23 张 WebP 添加来源信息，保留原压缩帧。"""

import argparse
import hashlib
import json
from io import BytesIO
from pathlib import Path
from xml.etree import ElementTree as ET

from PIL import Image

NS = "urn:lxm:daily-star:artwork:1"
RDF = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
XMP = "adobe:ns:meta/"


def label(deck, card, origin):
    return {
        "AIGC": {
            "Label": "1",
            "ContentProducer": "OpenAI",
            "ProduceID": origin["generation_output_id"],
            "ReservedCode1": "",
            "ContentPropagator": "LXM",
            "PropagateID": f"{deck}/{card}/{origin['image_sha256_before_metadata'][:24]}",
            "ReservedCode2": "",
        }
    }


def read_label(image):
    if not image.info.get("xmp"):
        return None
    field = ET.fromstring(image.info["xmp"]).find(f".//{{{NS}}}AIGC")
    if field is None:
        raise ValueError("素材已有其他来源的 XMP，请保留原件并核对来源")
    return json.loads(field.text)


def chunk(kind, data):
    return kind + len(data).to_bytes(4, "little") + data + bytes(len(data) % 2)


def prepare(raw, tag, expected_raw_digest):
    with Image.open(BytesIO(raw)) as original:
        old_tag = read_label(original)
        if old_tag == tag:
            return raw
        if old_tag or hashlib.sha256(raw).hexdigest() != expected_raw_digest:
            raise ValueError("素材来源或既有标识与登记不符")
        width, height = original.size
        pixels = original.tobytes()
    if raw[:4] != b"RIFF" or raw[8:16] != b"WEBPVP8 " or int.from_bytes(raw[4:8], "little") != len(raw) - 8:
        raise ValueError("此项目原图应为单帧标准 VP8 WebP")
    frame_size = int.from_bytes(raw[16:20], "little")
    if 20 + frame_size + frame_size % 2 != len(raw):
        raise ValueError("发现附加图像数据，请核对原始文件")
    for alias, namespace in (("x", XMP), ("rdf", RDF), ("lxm", NS)):
        ET.register_namespace(alias, namespace)
    packet = ET.Element(f"{{{XMP}}}xmpmeta")
    rdf = ET.SubElement(packet, f"{{{RDF}}}RDF")
    description = ET.SubElement(rdf, f"{{{RDF}}}Description", {f"{{{RDF}}}about": ""})
    ET.SubElement(description, f"{{{NS}}}AIGC").text = json.dumps(tag, separators=(",", ":"))
    # VP8X 的 XMP 位为 0x04，画布字段保存宽高减一的小端 24 位值。
    flags = bytes([4, 0, 0, 0]) + (width - 1).to_bytes(3, "little") + (height - 1).to_bytes(3, "little")
    payload = (
        b"WEBP" + chunk(b"VP8X", flags) + raw[12:] + chunk(b"XMP ", ET.tostring(packet, encoding="utf-8"))
    )
    tagged = b"RIFF" + len(payload).to_bytes(4, "little") + payload
    with Image.open(BytesIO(tagged)) as result:
        if read_label(result) != tag or result.tobytes() != pixels or len(tagged) > 150 * 1024:
            raise ValueError("元数据、画面或体积核验失败")
    return tagged


def main(folder):
    origins = json.loads((folder / "origins.json").read_text())["cards"]
    manifest = json.loads((folder / "assets.json").read_text())
    if set(origins) != set(manifest["cards"]):
        raise ValueError("生成记录与牌组不一致")
    for key, asset in manifest["cards"].items():
        path = folder / asset["filename"]
        raw = path.read_bytes()
        tagged = prepare(
            raw, label(manifest["version"], key, origins[key]), origins[key]["image_sha256_before_metadata"]
        )
        if raw != tagged:
            pending = path.with_suffix(".webp.tmp")
            pending.write_bytes(tagged)
            pending.replace(path)
    print(f"{len(origins)} 张牌图已核对生成来源和文件标识")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    main(parser.parse_args().folder)
