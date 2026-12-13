from __future__ import annotations

from pathlib import Path

from aiplat.codeintel import CodeIndexRepository, CodeIntel, PythonAdapter

FASTAPI = """\
from fastapi import APIRouter

router = APIRouter(prefix="/api")

PREFIX = "/dynamic"


@router.get("/items")
def list_items():
    return []


@router.post("/items")
def create_item():
    return {}


@router.get(PREFIX)
def dynamic_route():
    return []


other = object()


@other.get("/ignored")
def ignored():
    return []
"""

FLASK = """\
from flask import Blueprint

bp = Blueprint("main", __name__)


@bp.route("/upload", methods=["POST", "PUT"])
def upload():
    return ""


@bp.route("/status")
def status():
    return ""
"""


def _prepare(tmp_path: Path, repo, name: str, source: str):
    root = tmp_path / name
    (root / "src").mkdir(parents=True)
    (root / "src" / "app.py").write_text(source, encoding="utf-8")
    project = repo.create_project(name, str(root))
    payload = PythonAdapter().index(root)
    CodeIndexRepository(repo.db).replace(project.id, payload)
    return project, payload, CodeIntel(repo.db)


def test_fastapi_decorators_become_routes(tmp_path, repo):
    _, payload, _ = _prepare(tmp_path, repo, "fastapi-app", FASTAPI)

    routes = {
        (item.from_id, item.to_id) for item in payload.relations if item.kind == "route"
    }
    assert routes == {
        ("app.list_items", "route:GET /items"),
        ("app.create_item", "route:POST /items"),
    }


def test_flask_route_methods(tmp_path, repo):
    _, payload, _ = _prepare(tmp_path, repo, "flask-app", FLASK)

    routes = {(item.from_id, item.to_id) for item in payload.relations if item.kind == "route"}
    assert routes == {
        ("app.upload", "route:POST /upload"),
        ("app.upload", "route:PUT /upload"),
        ("app.status", "route:GET /status"),
    }


def test_routes_are_visible_in_symbol_relations(tmp_path, repo):
    project, _, intel = _prepare(tmp_path, repo, "fastapi-rel", FASTAPI)

    outgoing = intel.relations(project.id, "app.list_items", "out")

    assert any(
        item["kind"] == "route" and item["route"] == "GET /items"
        for item in outgoing
    )
