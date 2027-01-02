"""Read-only catalog of Markdown tutorials under docs/<locale>/tutorials."""

from __future__ import annotations

from pathlib import Path

from backend.settings import load_flat, normalize_gui_lang

_TEXT_SUFFIXES = {".md"}
_ASSET_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg"}
_SKIP_DIRS = {"images", "assets", "media"}
_GROUP_LABELS = {
    "": "第一次使用",
    "basics": "配置",
    "study": "开始研究",
    "panel": "控制面板",
    "workflow": "工作流",
}
_GROUP_ORDER = ["", "basics", "study", "panel", "workflow"]
_ENTRY_ORDER = [
    "README.md",
    "basics/setup.md",
    "basics/models.md",
    "basics/openlca.md",
    "study/foreground.md",
    "panel/overview.md",
    "panel/run-lca.md",
]
_DEFAULT_DOCS_LOCALE = "zh-CN"
_GUI_LANG_TO_DOCS = {"zh": "zh-CN", "en": "en"}


class TutorialPathError(ValueError):
    pass


def tutorial_catalog(project: Path) -> dict:
    root = _tutorial_root(project)
    if not root.is_dir():
        return {"groups": []}

    buckets: dict[str, list[dict[str, str]]] = {}
    for path in _collect(root):
        rel = path.resolve().relative_to(root.resolve()).as_posix()
        parts = path.relative_to(root).parts
        group_id = parts[0] if len(parts) > 1 else ""
        rest = parts[1:] if group_id else parts
        buckets.setdefault(group_id, []).append(
            {"path": rel, "label": _entry_label(rest, path)}
        )

    def sort_key(group_id: str) -> tuple:
        if group_id in _GROUP_ORDER:
            return (0, _GROUP_ORDER.index(group_id))
        return (1, group_id)

    groups = []
    for group_id in sorted(buckets, key=sort_key):
        entries = sorted(buckets[group_id], key=_entry_sort_key)
        groups.append(
            {
                "id": group_id or "overview",
                "label": _GROUP_LABELS.get(group_id, group_id),
                "entries": entries,
            }
        )
    return {"groups": groups}


def _entry_sort_key(item: dict[str, str]) -> tuple:
    path = item["path"]
    if path in _ENTRY_ORDER:
        return (0, _ENTRY_ORDER.index(path))
    return (1, path)


def resolve_tutorial_asset(project: Path, relative: str) -> Path:
    path = _resolve_path(project, relative, allowed_suffixes=_ASSET_SUFFIXES)
    if not path.is_file():
        raise FileNotFoundError(relative)
    return path


def read_tutorial_document(project: Path, relative: str) -> dict:
    path = _resolve_document(project, relative)
    try:
        content = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise TutorialPathError("document is not utf-8 text") from exc
    root = _tutorial_root(project).resolve()
    rel = path.resolve().relative_to(root).as_posix()
    label = _file_label(path.name)
    return {
        "path": rel,
        "label": label,
        "title": _document_title(path, content, label),
        "kind": "markdown",
        "content": content,
    }


def first_tutorial_path(project: Path) -> str | None:
    catalog = tutorial_catalog(project)
    for group in catalog["groups"]:
        if group["entries"]:
            return group["entries"][0]["path"]
    return None


def _tutorial_root(project: Path) -> Path:
    locale = _docs_locale(project)
    candidate = project / "docs" / locale / "tutorials"
    if candidate.is_dir():
        return candidate
    return project / "docs" / _DEFAULT_DOCS_LOCALE / "tutorials"


def _docs_locale(project: Path) -> str:
    try:
        gui_lang = normalize_gui_lang(load_flat(project).get("GUI_LANG") or "zh")
    except OSError:
        gui_lang = "zh"
    return _GUI_LANG_TO_DOCS.get(gui_lang, _DEFAULT_DOCS_LOCALE)


def _collect(root: Path) -> list[Path]:
    resolved_root = root.resolve()
    found = []
    for path in root.rglob("*"):
        if not path.is_file() or path.suffix.lower() not in _TEXT_SUFFIXES:
            continue
        relative = path.relative_to(root)
        if any(part.startswith(".") for part in relative.parts):
            continue
        if relative.parts and relative.parts[0] in _SKIP_DIRS:
            continue
        if not path.resolve().is_relative_to(resolved_root):
            continue
        found.append(path)
    return sorted(found, key=lambda path: path.relative_to(root).as_posix())


def _resolve_document(project: Path, relative: str) -> Path:
    path = _resolve_path(project, relative, allowed_suffixes=_TEXT_SUFFIXES)
    if not path.is_file():
        raise FileNotFoundError(relative)
    return path


def _resolve_path(project: Path, relative: str, *, allowed_suffixes: set[str]) -> Path:
    root = _tutorial_root(project).resolve()
    if not relative or relative.startswith(("/", "\\")) or "\\" in relative:
        raise TutorialPathError("invalid tutorial path")
    candidate = (root / relative).resolve()
    if not candidate.is_relative_to(root):
        raise TutorialPathError("invalid tutorial path")
    if candidate.suffix.lower() not in allowed_suffixes:
        raise TutorialPathError("unsupported tutorial document")
    return candidate


def _file_label(name: str) -> str:
    lowered = name.lower()
    if lowered == "readme.md":
        return "教程首页"
    if lowered.endswith(".md"):
        return name[: -len(".md")]
    return Path(name).stem


def _entry_label(parts: tuple[str, ...], path: Path) -> str:
    *dirs, filename = parts
    if path.suffix.lower() == ".md":
        try:
            content = path.read_text(encoding="utf-8")
        except OSError:
            content = ""
        title = _document_title(path, content, "")
        if title:
            return title
    label = _file_label(filename)
    if dirs:
        return " / ".join((*dirs, label))
    return label


def _document_title(path: Path, content: str, fallback: str) -> str:
    if path.suffix.lower() != ".md":
        return fallback
    for line in content.splitlines():
        if line.startswith("# "):
            title = line[2:].strip()
            if title:
                return title
    return fallback
