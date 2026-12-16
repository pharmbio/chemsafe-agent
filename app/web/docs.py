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

from app import config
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
LOGO_DIR = TEMPLATE.parent / "img" / "org_logo"
_EXTERNAL = "target='_blank' rel='noopener noreferrer'"


def _logo(path: str, name: str) -> str:
    '''An <img> for a logo listed in `resources.py`, served from `static/img/org_logo/`.

    Returns an empty string when the file is missing, so a logo can be added later without touching this module.
    '''

    file = Path(path).name
    if not (LOGO_DIR / file).is_file():
        return ""
    return f"<img class='org-logo' src='/static/img/org_logo/{escape(file, quote=True)}' alt='{escape(name)} logo' loading='lazy'>"


def _link(url: str, label: str) -> str:
    return f"<a href='{escape(url, quote=True)}' {_EXTERNAL}>{escape(label)}</a>"


def _table(head: List[str], rows: List[List[str]], logo_first: bool = False) -> str:
    header = "".join(f"<th>{escape(cell)}</th>" for cell in head)
    body = ""
    for row in rows:
        cells = "".join(
            f"<td class='logo-cell'>{cell}</td>" if logo_first and i == 0 else f"<td>{cell}</td>"
            for i, cell in enumerate(row)
        )
        body += f"<tr>{cells}</tr>"
    return f"<table><thead><tr>{header}</tr></thead><tbody>{body}</tbody></table>"


def _databases() -> str:
    rows = [
        [_logo(d["logo"], d["name"]), _link(d["url"], d["name"]), escape(d["provider"]), escape(d["description"])]
        for d in DATABASES
    ]
    return _table(["", "Database", "Provider", "What it provides"], rows, logo_first=True)


def _collection(collection: Dict[str, str], extra: str = "") -> str:
    '''A model collection header: its logo, a linked name and a one-line description.'''

    return (
        "<div class='collection'>"
        f"{_logo(collection['logo'], collection['name'])}"
        f"<div><b>{_link(collection['url'], collection['name'])}</b>"
        f"<p>{escape(collection['description'])}{extra}</p></div></div>"
    )


def _models() -> str:
    safechem = [
        [f"<span class='mono'>{escape(m['name'])}</span>", escape(m["endpoint"]),
         _link(docs, docs.removeprefix("https://"))]
        for m in PREDICTIVE_MODELS
        for docs in [model_url(m["name"]) + "/redoc"]
    ]
    admet = [[escape(category), escape(", ".join(names))] for category, names in ADMET_AI_MODELS.items()]
    return (
        _collection(MODEL_COLLECTION)
        + _table(["Model", "Endpoint", "Service"], safechem)
        + _collection(ADMET_AI_COLLECTION)
        + _table(["Category", "Endpoints"], admet)
    )


def _agent_models() -> str:
    '''Which LLM each graph node uses, read from `app/config.py` so it follows the env overrides.'''

    rows = [
        ("Task classifier", "task_classifier", config.TASK_CLASSIFIER_MODEL),
        ("Planning agent", "planning_agent", config.PLANNING_MODEL),
        ("Approval judge", "human_chat (plan approval)", config.APPROVAL_JUDGE_MODEL),
        ("Execute agent", "execute_agent_free, execute_agent_plan, execute_agent_followup", config.EXECUTE_MODEL),
        ("Critic agent", "critic_agent", config.CRITIC_MODEL),
        ("Summary agent", "summary_agent_simple, summary_agent_complex, summary_agent_meta", config.SUMMARY_MODEL),
        ("Context summary", "context_summary_*", config.CONTEXT_SUMMARY_MODEL),
    ]
    body = [[escape(a), f"<span class='mono'>{escape(n)}</span>", f"<span class='mono'>{escape(m)}</span>"] for a, n, m in rows]
    return _table(["Agent", "Graph node", "LLM"], body)


def _guidelines() -> str:
    parts: List[str] = []
    for key, org in GUIDELINE_ORGANIZATIONS.items():
        docs = sorted((d for d in GUIDELINES if d["organization"] == key), key=lambda d: d["category"])
        if not docs:
            continue
        rows = [[_link(d["url"], d["title"]), escape(d["category"])] for d in docs]
        parts.append(
            f"<div class='collection'>{_logo(org['logo'], org['name'])}<h4>{escape(org['name'])}</h4></div>"
            + _table(["Title", "Category"], rows)
        )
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
        ("<!--AGENT_MODELS-->", _agent_models),
        ("<!--DATABASES-->", _databases),
        ("<!--MODELS-->", _models),
        ("<!--GUIDELINES-->", _guidelines),
    ):
        page = page.replace(marker, build())
    return page


__all__ = ["documentation_html"]
