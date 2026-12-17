"""Gap 5 contract test: every frontend api.ts endpoint must exist in the backend.

Parses (no imports of app code, pure file reading so it also fails on a tree
where the app cannot boot):

* ``frontend/src/lib/api.ts`` for ``api.<method>(...)``, ``apiJson(...)``,
  ``apiCall(...)`` and ``fetchWithAuth(...)`` endpoint literals, including
  template literals (``${id}`` -> path param), string concatenation
  (``'/plugins/load/' + name`` -> path param) and the SSE progress-stream URL.
* ``backend/app/main.py`` ``include_router`` prefixes (resolving
  ``from app.api import X as Y`` aliases) plus each ``backend/app/api/*.py``
  router's own ``APIRouter(prefix=...)`` and ``@router.<method>("...")``
  decorators, and ``@app.<method>`` routes in main.py.

Fails listing every frontend endpoint with no matching backend route
(method + path, path params normalised). Reintroducing a dead endpoint
(e.g. the removed knowledge-graph / shots-rank / stories / regenerate
calls) makes this test fail.
"""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
API_TS = REPO_ROOT / "frontend" / "src" / "lib" / "api.ts"
MAIN_PY = REPO_ROOT / "backend" / "app" / "main.py"
API_DIR = REPO_ROOT / "backend" / "app" / "api"

_METHODS = ("get", "post", "put", "patch", "delete")


def _normalise(path: str) -> str:
    path = path.split("?")[0]
    path = re.sub(r"\$\{[^}]+\}", "{p}", path)  # ${projectId}
    path = re.sub(r"\{[^}]+\}", "{p}", path)  # {project_id}
    if path.startswith("/") and not path.startswith("/api/v1"):
        path = "/api/v1" + path
    return path.rstrip("/") or "/"


def _backend_routes() -> set[tuple[str, str]]:
    main_src = MAIN_PY.read_text(encoding="utf-8")

    # Resolve `from app.api import color_grading as color_grading_api` aliases.
    alias_to_module: dict[str, str] = {}
    for m in re.finditer(r"from app\.api import ([\w, ]+)", main_src):
        for part in m.group(1).split(","):
            part = part.strip()
            if not part:
                continue
            if " as " in part:
                module, alias = [x.strip() for x in part.split(" as ")]
                alias_to_module[alias] = module
            else:
                alias_to_module[part] = part

    routes: set[tuple[str, str]] = set()
    for m in re.finditer(
        r"app\.include_router\((\w+)\.router,\s*prefix=['\"]([^'\"]*)['\"]", main_src
    ):
        alias, mount_prefix = m.group(1), m.group(2)
        module = alias_to_module.get(alias, alias)
        module_file = API_DIR / f"{module}.py"
        assert module_file.exists(), f"router module missing: {module_file}"
        src = module_file.read_text(encoding="utf-8")

        inner_prefix = ""
        router_decl = re.search(r"APIRouter\(([^)]*)\)", src)
        if router_decl:
            pm = re.search(r"prefix=['\"]([^'\"]*)['\"]", router_decl.group(1))
            if pm:
                inner_prefix = pm.group(1)

        for dm in re.finditer(
            r"@router\.(" + "|".join(_METHODS) + r")\(\s*['\"]([^'\"]*)['\"]", src
        ):
            routes.add(
                (dm.group(1).upper(), _normalise(mount_prefix + inner_prefix + dm.group(2)))
            )

    for dm in re.finditer(
        r"@app\.(" + "|".join(_METHODS) + r")\(\s*['\"]([^'\"]*)['\"]", main_src
    ):
        routes.add((dm.group(1).upper(), _normalise(dm.group(2))))

    return routes


def _call_arguments(src: str, open_paren: int) -> str:
    """Return the text inside the parenthesised call starting at open_paren."""
    depth = 0
    quote = None
    i = open_paren
    while i < len(src):
        ch = src[i]
        if quote:
            if ch == "\\":
                i += 2
                continue
            if ch == quote:
                quote = None
        elif ch in ("'", '"', "`"):
            quote = ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return src[open_paren : i + 1]
        i += 1
    return src[open_paren:]


def _frontend_endpoints() -> list[tuple[str, str]]:
    src = API_TS.read_text(encoding="utf-8")
    endpoints: list[tuple[str, str]] = []

    def _concat_param(tail: str) -> str:
        # '/plugins/load/' + name  ->  path param;  '/entries' + (q ? ...) -> query, ignore
        return "{p}" if re.match(r"\s*\+\s*[A-Za-z_$][\w$]*\s*[,)]", tail) else ""

    # api.get/post/put/patch/delete(`...` | '...' | "...")
    for m in re.finditer(
        r"\bapi\.(" + "|".join(_METHODS) + r")(?:<[^>]*>)?\(\s*([`'\"])(.*?)\2",
        src,
        re.S,
    ):
        tail = src[m.end() : m.end() + 60]
        endpoints.append((m.group(1).upper(), _normalise(m.group(3) + _concat_param(tail))))

    # apiJson / apiCall / fetchWithAuth('...', { method: 'POST', ... }) — default GET.
    # The definition of fetchWithAuth itself takes a variable, so it never matches
    # the string-literal pattern. The method is searched only inside this call's
    # own argument list (balanced parens), never in a neighbouring call.
    for m in re.finditer(
        r"\b(?:apiJson|apiCall|fetchWithAuth)(?:<[^>]*>)?\(\s*([`'\"])(.*?)\1",
        src,
        re.S,
    ):
        tail = _call_arguments(src, src.index("(", m.start()))
        method_match = re.search(r"method:\s*['\"](\w+)['\"]", tail)
        method = method_match.group(1).upper() if method_match else "GET"
        endpoints.append((method, _normalise(m.group(2) + _concat_param(tail[m.end() - src.index("(", m.start()):]))))

    # SSE progress-stream URL built from the configured API base.
    for m in re.finditer(r"`\$\{base\}(/api/v1/[^`]*)`", src):
        endpoints.append(("GET", _normalise(m.group(1))))

    return endpoints


def test_every_frontend_endpoint_has_a_backend_route():
    backend = _backend_routes()
    frontend = _frontend_endpoints()

    # Guard against the parser silently matching nothing (which would make
    # this test vacuously green).
    assert len(backend) > 200, f"suspiciously few backend routes parsed: {len(backend)}"
    assert len(frontend) > 150, f"suspiciously few frontend endpoints parsed: {len(frontend)}"

    dead = sorted({ep for ep in frontend if ep not in backend})
    assert not dead, (
        "frontend/src/lib/api.ts calls endpoints with no backend route "
        "(implement the route or remove the call):\n"
        + "\n".join(f"  {method} {path}" for method, path in dead)
    )


def test_removed_dead_endpoints_stay_removed():
    src = API_TS.read_text(encoding="utf-8")
    for fragment in (
        "knowledge-graph",
        "/shots/rank",
        "/stories",
        "/regenerate",
        "ai-critic/self-revise",
        "ai-critic/auto-fix",
    ):
        assert fragment not in src, f"dead endpoint fragment reintroduced in api.ts: {fragment}"


def test_deleted_dead_frontend_files_stay_deleted():
    src_dir = REPO_ROOT / "frontend" / "src"
    for rel in (
        "components/layout/NLEWorkspace.tsx",
        "components/media/MediaBrowser.tsx",
        "components/rendering/RenderPanel.tsx",
        "components/rendering/VideoPreview.tsx",
        "components/templates/TemplateLibrary.tsx",
        "components/styles/StyleClonerModal.tsx",
        "components/MediaUpload.tsx",
    ):
        assert not (src_dir / rel).exists(), f"dead frontend file reintroduced: {rel}"

    offenders = [
        str(path.relative_to(REPO_ROOT))
        for path in src_dir.rglob("*.tsx")
        if "MOCK_" in path.read_text(encoding="utf-8")
    ] + [
        str(path.relative_to(REPO_ROOT))
        for path in src_dir.rglob("*.ts")
        if "MOCK_" in path.read_text(encoding="utf-8")
    ]
    assert not offenders, f"MOCK_ data found in frontend/src: {offenders}"


# --- Expanded mandate: every page/panel/button/field wired, zero dead/fake ---

# Team C owns these two panels (Gap 4); excluded from the mock scan only.
_TEAM_C_PANELS = {"EssentialGraphicsPanel.tsx", "LumetriPanel.tsx"}
# api.ts helpers used internally by other api.ts functions, not by components.
_INTERNAL_API_EXPORTS = {"getCookieValue", "apiCall", "apiJson", "fetchWithAuth", "api"}


def _frontend_sources() -> dict[Path, str]:
    src_dir = REPO_ROOT / "frontend" / "src"
    return {
        path: path.read_text(encoding="utf-8")
        for path in sorted(src_dir.rglob("*.ts*"))
    }


def test_every_component_is_reachable():
    """No dead panels: every component file is imported by another file."""
    sources = _frontend_sources()
    src_dir = REPO_ROOT / "frontend" / "src"
    dead = []
    for path, _text in sources.items():
        if "components" not in path.parts or path.suffix != ".tsx":
            continue
        name = path.stem
        importers = [
            other
            for other, other_text in sources.items()
            if other != path and re.search(rf"\b{re.escape(name)}\b", other_text)
        ]
        if not importers:
            dead.append(str(path.relative_to(src_dir)))
    assert not dead, f"unreachable (dead) frontend components: {dead}"


def test_every_button_has_a_handler():
    """No dead buttons: each <button> has onClick or type=submit.

    components/Button.tsx is the shared primitive and forwards {...props}
    (including onClick) from its callers, so it is exempt by name.
    """
    offenders = []
    for path, text in _frontend_sources().items():
        if path.name == "Button.tsx":
            continue
        for m in re.finditer(r"<button\b[^>]*>", text, re.S):
            tag = m.group(0)
            if "onClick" not in tag and 'type="submit"' not in tag:
                line = text[: m.start()].count("\n") + 1
                offenders.append(f"{path.name}:{line}")
    assert not offenders, f"buttons without onClick/submit: {offenders}"


def test_every_field_is_wired():
    """No dead fields: each input/select/textarea is controlled (onChange),
    a file picker, or readOnly. components/Input.tsx forwards {...props}."""
    offenders = []
    for path, text in _frontend_sources().items():
        if path.name == "Input.tsx":
            continue
        for m in re.finditer(r"<(input|select|textarea)\b[^>]*>", text, re.S):
            tag = m.group(0)
            if "onChange" not in tag and 'type="file"' not in tag and "readOnly" not in tag:
                line = text[: m.start()].count("\n") + 1
                offenders.append(f"{path.name}:{line}")
    assert not offenders, f"fields without onChange: {offenders}"


def test_no_mock_todo_or_console_log_in_frontend():
    offenders = []
    for path, text in _frontend_sources().items():
        if path.name in _TEAM_C_PANELS:
            continue
        for i, line in enumerate(text.splitlines(), 1):
            if re.search(r"console\.log|TODO|FIXME|\bmock\b|MOCK_", line, re.I):
                offenders.append(f"{path.name}:{i}: {line.strip()[:100]}")
    assert not offenders, "mock/TODO/console.log in frontend/src:\n" + "\n".join(offenders)


def test_every_api_export_is_used():
    """No dead api.ts wrappers: each export is used by a component/page
    (internal helpers allowlisted above)."""
    sources = _frontend_sources()
    api_text = API_TS.read_text(encoding="utf-8")
    others = "\n".join(
        text for path, text in sources.items() if path != API_TS
    )
    unused = [
        name
        for name in re.findall(r"export (?:const|function|async function) (\w+)", api_text)
        if name not in _INTERNAL_API_EXPORTS
        and not re.search(rf"\b{re.escape(name)}\b", others)
    ]
    assert not unused, f"api.ts exports used by no page/panel: {unused}"


def test_review_portal_page_and_share_link():
    portal = REPO_ROOT / "frontend" / "src" / "app" / "review" / "[token]" / "page.tsx"
    assert portal.exists(), "public review portal /review/[token] missing"
    portal_text = portal.read_text(encoding="utf-8")
    assert "reviewPortalApi" in portal_text
    for state in ("password", "expired", "not-found"):
        assert state in portal_text, f"review portal missing {state} state"

    share = (
        REPO_ROOT / "frontend" / "src" / "components" / "review" / "ShareModal.tsx"
    ).read_text(encoding="utf-8")
    assert "/review/${token}" in share, "ShareModal must link the portal page"
    assert "review_path" not in share, "ShareModal must not link the backend JSON URL"
