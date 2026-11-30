"""上传本项目原创新版图像，只新增私有且不可覆盖的 OSS 草稿对象。"""

import argparse
import json
from pathlib import Path

from backend.services.daily_star_assets import project_bucket, proxy_url, store_draft


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--receipt", required=True, type=Path)
    parser.add_argument(
        "--update-manifest", action="store_true", help="将已核验的对象摘要写入本地待审素材清单"
    )
    args = parser.parse_args()
    deck = args.folder.name
    files = {"back": list(args.folder.glob("tarot_back_v1.webp"))}
    for i in range(22):
        files[f"major-{i:02}"] = list(args.folder.glob(f"tarot_major_{i:02}_*_v1.webp"))
    if any(len(paths) != 1 for paths in files.values()):
        raise ValueError("请先补齐一张牌背和 22 张牌面")
    bucket = project_bucket()
    records = {}
    for card, (path,) in files.items():
        records[card] = dict(filename=path.name, **store_draft(bucket, deck, card, path.read_bytes()))
    receipt = {
        "deck": deck,
        "origin": "LXM 原创插画 / imagegen",
        "storage": "OSS 私有草稿",
        "objects": records,
    }
    args.receipt.parent.mkdir(parents=True, exist_ok=True)
    output = args.receipt.with_suffix(".tmp")
    output.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n")
    output.replace(args.receipt)
    if args.update_manifest:
        path = args.folder / "assets.json"
        manifest = json.loads(path.read_text())
        if manifest["version"] != deck or set(manifest["cards"]) != set(records):
            raise ValueError("清单与牌组记录不一致")
        for card, record in records.items():
            entry = manifest["cards"][card]
            for key in ("filename", "object_key", "sha256", "size_bytes", "width", "height", "mime_type"):
                entry[key] = record[key]
            entry.update(
                version=record["sha256"][:24],
                url=proxy_url(deck, card, record["sha256"]),
                approved=False,
                review="",
                verified=True,
            )
        pending = path.with_suffix(".tmp")
        pending.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
        pending.replace(path)
    print(f"{len(records)} 张图像通过 OSS 私有回读验证")


if __name__ == "__main__":
    main()
