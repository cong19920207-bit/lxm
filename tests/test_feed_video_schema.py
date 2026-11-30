"""v8 STEP-001. The MySQL case reconstructs legacy feed tables from frozen revisions."""
import hashlib
import json
import os
from datetime import datetime
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, event, inspect, select, text
from sqlalchemy.engine import URL
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.database import Base
from backend.models.feed_post import FeedPost
from backend.models.feed_video import (
    FeedPin, FeedPublication, FeedVideoAsset, FeedVideoEdit, FeedVideoSelection, FeedVideoTask,
)

WHEN = datetime(2026, 11, 24, 9, 5)
DIGEST = hashlib.sha256(b"verified fixture bytes").hexdigest()
SAMPLES = [(101, "文字", []), (102, "单图", ["b.webp"]), (103, "相册", ["c.webp", "a.webp"])]


@pytest.fixture(autouse=True)
def isolated_schema_environment(monkeypatch):
    # Neither the temporary MySQL database nor SQLite is an activated S15 environment.
    monkeypatch.setenv("MEMORY_RUNTIME_ENVIRONMENT_ID", "")


def fixture_post(pid, *, images=None, **values):
    return FeedPost(id=pid, scheduled_publish_time=WHEN, content_text=f"样本 {pid}",
                    generation_status="ready", image_urls=images, city="杭州", season="秋",
                    emotion="平静", base_likes=1, like_multiplier=1, dedup_hash=str(pid), **values)


def seed_edit(db, pid, eid, version, state):
    db.add(FeedVideoEdit(id=eid, post_id=pid, admin_id=1, base_post_version=1, state=state))
    db.flush()
    db.add(FeedVideoTask(id=eid + 100, edit_id=eid, post_id=pid, media_version=version,
                         state="ready", master_path=f"masters/{version}.mp4",
                         master_verified_at=WHEN, master_sha256=DIGEST))
    db.flush()
    db.add(FeedVideoSelection(post_id=pid, edit_id=eid, media_version=version))
    for kind in ("video", "preview", "cover_small", "cover_large"):
        is_movie = kind in ("video", "preview")
        key = f"{version}/{kind}." + ("mp4" if is_movie else "webp")
        db.add(FeedVideoAsset(media_version=version, kind=kind, object_key=key,
                              mime_type="video/mp4" if is_movie else "image/webp",
                              public_url=f"https://fixture.invalid/{key}", width=240, height=180,
                              size_bytes=2000, duration_ms=3000 if is_movie else None,
                              sha256=DIGEST, verified_at=WHEN))
    db.flush()


def verify_versions(engine):
    with Session(engine) as db, db.begin():
        db.add(fixture_post(104, media_kind="video"))
        db.flush()
        seed_edit(db, 104, 201, "v-old", "submitted")
        db.add(FeedPublication(post_id=104, edit_id=201))
        db.add(FeedPin(post_id=104, position=1))
    with Session(engine) as db, db.begin():
        seed_edit(db, 104, 202, "v-replacement", "draft")

    with Session(engine) as db:
        selection = db.get(FeedVideoSelection, db.get(FeedPublication, 104).edit_id)
        assert (selection.edit_id, selection.media_version) == (201, "v-old")
        assets = db.scalars(select(FeedVideoAsset.object_key).where(
            FeedVideoAsset.media_version == selection.media_version)).all()
        assert set(assets) == {"v-old/video.mp4", "v-old/preview.mp4", "v-old/cover_small.webp", "v-old/cover_large.webp"}
        task = db.get(FeedVideoTask, 302)
        assert (task.edit_id, task.media_version, task.source_path, task.master_path,
                task.master_verified_at, task.master_sha256) == (
                    202, "v-replacement", None, "masters/v-replacement.mp4", WHEN, DIGEST)
        with pytest.raises(IntegrityError):
            db.add(FeedPin(post_id=101, position=1))
            db.flush()
        db.rollback()
        with pytest.raises(IntegrityError):
            db.add(FeedPublication(post_id=101, edit_id=202))
            db.flush()


def test_sqlite_post_ownership_and_recovery():
    engine = create_engine("sqlite://")
    event.listen(engine, "connect", lambda conn, _: conn.execute("PRAGMA foreign_keys=ON"))
    Base.metadata.create_all(engine)
    with Session(engine) as db, db.begin():
        db.add(fixture_post(101))
    verify_versions(engine)
    engine.dispose()


def legacy_snapshot(conn):
    posts = conn.execute(text("SELECT id,content_text,scheduled_publish_time,image_urls FROM feed_post ORDER BY id"))
    def interactions(table):
        return conn.execute(text(f"SELECT post_id,id,user_id FROM {table} ORDER BY post_id,id")).all()
    return ([(pid, body, when, json.loads(images)) for pid, body, when, images in posts],
            interactions("feed_like"), interactions("feed_comment"))


@pytest.mark.skipif(not os.getenv("FEED_TEST_MYSQL_PORT"), reason="requires a loopback MySQL test instance")
def test_mysql_upgrade(monkeypatch):
    name = "feed_v8_test_" + uuid4().hex
    args = dict(host="127.0.0.1", port=int(os.environ["FEED_TEST_MYSQL_PORT"]),
                username="root", password=os.environ["FEED_TEST_MYSQL_PASSWORD"])
    server = create_engine(URL.create("mysql+pymysql", **args))
    engine = create_engine(URL.create("mysql+pymysql", database=name, **args))
    for key, value in {"HOST":args["host"], "PORT":str(args["port"]), "USER":"root",
                       "PASSWORD":args["password"], "DATABASE":name}.items():
        monkeypatch.setenv("MYSQL_" + key, value)
    with server.begin() as conn:
        conn.exec_driver_sql(f"CREATE DATABASE `{name}` CHARACTER SET utf8mb4")
    try:
        config = Config("alembic.ini")
        with engine.begin() as conn:
            conn.exec_driver_sql("CREATE TABLE users (id INT PRIMARY KEY)")
            conn.exec_driver_sql("CREATE TABLE relationship (id INT PRIMARY KEY)")
            conn.exec_driver_sql("CREATE TABLE agent_message (id INT PRIMARY KEY, trigger_type VARCHAR(10) NOT NULL)")
        command.stamp(config, "v5_covers_beijing_001")
        command.upgrade(config, "v6e_display_comments_001")
        # No unrelated modules are needed. Apply the remaining prior feed revision.
        command.stamp(config, "v9y_dialogue_router_001")
        command.upgrade(config, "v9z_feed_comment_idem_001")
        with engine.begin() as conn:
            assert "media_kind" not in {c["name"] for c in inspect(conn).get_columns("feed_post")}
            conn.exec_driver_sql("INSERT INTO users (id) VALUES (1)")
            for pid, body, images in SAMPLES:
                conn.execute(text("""INSERT INTO feed_post
                    (id,content_text,scheduled_publish_time,image_urls,generation_status,emotion,city,season,
                    base_likes,like_multiplier,real_likes,is_visible,dedup_hash)
                    VALUES (:p,:b,:t,:i,'ready','平静','杭州','秋',1,1,1,1,'fixture')"""),
                             dict(p=pid, b=body, t=WHEN, i=json.dumps(images)))
                conn.execute(text("INSERT INTO feed_like (id,user_id,post_id) VALUES (:i,1,:p)"), dict(i=pid+400, p=pid))
                conn.execute(text("INSERT INTO feed_comment (id,user_id,post_id,content) VALUES (:i,1,:p,'评论')"),
                             dict(i=pid+500, p=pid))
            before = legacy_snapshot(conn)
            assert before == ([(pid, body, WHEN, images) for pid, body, images in SAMPLES],
                              [(pid, pid+400, 1) for pid, _, _ in SAMPLES],
                              [(pid, pid+500, 1) for pid, _, _ in SAMPLES])
        command.upgrade(config, "v10a_feed_video_001")
        command.upgrade(config, "v10a_feed_video_001")
        with engine.connect() as conn:
            assert conn.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one() == "v10a_feed_video_001"
            assert legacy_snapshot(conn) == before
            assert conn.exec_driver_sql("SELECT media_kind,post_version FROM feed_post").all() == [("image_text", 1)] * 3
            assert conn.exec_driver_sql("SELECT COUNT(*) FROM feed_pin").scalar_one() == 0
        command.upgrade(config, "v10d_feed_expiry_001")
        with Session(engine) as db, db.begin():
            legacy = fixture_post(105, media_kind="video", hashtags=["旧话题"])
            legacy.emotion = "期待"
            db.add(legacy)
            db.flush()
            db.execute(text("""INSERT INTO feed_video_edit
                (post_id,admin_id,base_post_version,state,content_text,frame_mode,frame_position,created_at,last_edited_at)
                VALUES (105,1,1,'draft','旧草稿','crop',50,:now,:now)"""), {"now": WHEN})
        command.upgrade(config, "v10e_feed_video_fields_001")
        with Session(engine) as db:
            draft = db.scalars(select(FeedVideoEdit).where(FeedVideoEdit.post_id==105)).one()
            assert (draft.content_text, draft.hashtags, draft.emotion) == ("旧草稿", ["旧话题"], "期待")
        verify_versions(engine)
    finally:
        engine.dispose()
        with server.begin() as conn:
            conn.exec_driver_sql(f"DROP DATABASE `{name}`")
        server.dispose()
