'''The documentation page: a static template plus tables built from `app/resources.py`.

The databases, models and guideline documents stay defined in one place (`resources.py`),
so the page cannot drift from what the agents are told to use. The template marks where
each table goes with an HTML comment.
'''

from __future__ import annotations

from functools import lru_cache
from html import escape
from pathlib import Path
from typing import Dict, List

from app.resources import (
    ADMET_AI_COLLECTION,
    ADMET_AI_MODELS,
    DATABASES,
    GUIDELINE_ORGANIZATIONS,
    GUIDELINES,
    MODEL_COLLECTION,
    PREDICTIVE_MODELS,
    model_url,
)

TEMPLATE = Path(__file__).resolve().parent / "static" / "documentation.html"
_EXTERNAL = "target='_blank' rel='noopener noreferrer'"


def _link(url: str, label: str) -> str:
    return f"<a href='{escape(url, quote=True)}' {_EXTERNAL}>{escape(label)}</a>"


def _table(head: List[str], rows: List[List[str]]) -> str:
    header = "".join(f"<th>{escape(cell)}</th>" for cell in head)
    body = "".join("<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in rows)
    return f"<table><thead><tr>{header}</tr></thead><tbody>{body}</tbody></table>"


def _databases() -> str:
    rows = [
        [_link(d["url"], d["name"]), escape(d["provider"]), escape(d["description"])]
        for d in DATABASES
    ]
    return _table(["Database", "Provider", "What it provides"], rows)


def _models() -> str:
    safechem = [
        [f"<span class='mono'>{escape(m['name'])}</span>", escape(m["endpoint"]),
         _link(model_url(m["name"]), model_url(m["name"]).removeprefix("https://"))]
        for m in PREDICTIVE_MODELS
    ]
    admet = [[escape(category), escape(", ".join(names))] for category, names in ADMET_AI_MODELS.items()]
    return (
        f"<p>{_link(MODEL_COLLECTION['url'], MODEL_COLLECTION['name'])}. {escape(MODEL_COLLECTION['description'])}</p>"
        + _table(["Model", "Endpoint", "Service"], safechem)
        + f"<p>{_link(ADMET_AI_COLLECTION['url'], ADMET_AI_COLLECTION['name'])}. {escape(ADMET_AI_COLLECTION['description'])}</p>"
        + _table(["Category", "Endpoints"], admet)
    )


def _guidelines() -> str:
    parts: List[str] = []
    for key, org in GUIDELINE_ORGANIZATIONS.items():
        docs = sorted((d for d in GUIDELINES if d["organization"] == key), key=lambda d: d["category"])
        if not docs:
            continue
        rows = [[_link(d["url"], d["title"]), escape(d["category"])] for d in docs]
        parts.append(f"<h4>{escape(org['name'])}</h4>" + _table(["Title", "Category"], rows))
    return "".join(parts)


@lru_cache(maxsize=1)
def documentation_html() -> str:
    '''The documentation page with its resource tables filled in.

    Returns:
    ----------
    html (str): the full page. Built once per process; the template and `resources.py` change only with a deploy.
    '''

    page = TEMPLATE.read_text(encoding="utf-8")
    for marker, build in (
        ("<!--DATABASES-->", _databases),
        ("<!--MODELS-->", _models),
        ("<!--GUIDELINES-->", _guidelines),
    ):
        page = page.replace(marker, build())
    return page


__all__ = ["documentation_html"]
