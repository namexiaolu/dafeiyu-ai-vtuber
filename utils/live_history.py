"""Persistent dialogue shared by the broadcaster, WebUI and stage."""

from contextlib import closing
from datetime import datetime
from pathlib import Path
import sqlite3

from utils.my_log import logger


PATH = Path(__file__).resolve().parents[1] / "data" / "live-dialogue.db"


def _connect():
    connection = sqlite3.connect(PATH, timeout=2)
    connection.row_factory = sqlite3.Row
    return connection


def record(kind, name, content, public=False):
    if not isinstance(content, str) or not content.strip():
        return
    try:
        with closing(_connect()) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS dialogue (id INTEGER PRIMARY KEY, kind TEXT, "
                "name TEXT, content TEXT, stamp TEXT, public INTEGER)"
            )
            cursor = db.execute(
                "INSERT INTO dialogue (kind,name,content,stamp,public) VALUES (?,?,?,?,?)",
                (kind, name, content, datetime.now().isoformat(timespec="seconds"), public),
            )
            return cursor.lastrowid
    except sqlite3.Error as error:
        logger.warning(f"直播对话写入失败（{type(error).__name__}）")


def publish_comment(message_id):
    try:
        with closing(_connect()) as db, db:
            db.execute("UPDATE dialogue SET public=1 WHERE id=? AND kind='comment'", (message_id,))
    except sqlite3.Error as error:
        logger.warning(f"直播弹幕发布失败（{type(error).__name__}）")


def recent(limit=100, before=None, public=False):
    if not PATH.exists():
        return []
    try:
        with closing(_connect()) as db:
            rows = db.execute(
                "SELECT id,kind,name,content,stamp FROM dialogue "
                "WHERE id < COALESCE(?, 9223372036854775807) AND (? = 0 OR public = 1) "
                "ORDER BY id DESC LIMIT ?",
                (before, public, limit),
            )
            return [dict(row) for row in rows]
    except sqlite3.Error as error:
        if "no such table" not in str(error):
            logger.warning(f"直播对话读取失败（{type(error).__name__}）")
        return []
