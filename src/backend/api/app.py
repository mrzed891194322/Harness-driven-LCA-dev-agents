"""FastAPI application — sole browser business API."""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from backend.core.agents.assignment_models import (
    load_default_model,
    load_default_thinking,
    save_default_model,
    save_default_thinking,
)
from backend.core.runtime.model_profiles import (
    allocate_profile_id,
    delete_local_profile,
    load_profiles,
    resolve_model_profile,
    upsert_local_profile,
)
from backend.lca.api import router as lca_router
from backend.pi_client.process import close_shared_runtime, shared_runtime
from backend.services.auth_login_service import (
    login_status,
    logout_provider,
    reply_login_prompt,
    start_oauth_login,
)
from backend.services.credentials_service import (
    available_providers,
    clear_provider_key,
    credentials_status,
    delete_custom_endpoint,
    list_custom_endpoints,
    list_provider_catalog,
    provider_overrides_status,
    save_custom_endpoint,
    save_provider_key,
    set_provider_api,
    set_provider_base_url,
)
from backend.services.diagnostics_service import (
    environment_report,
    openlca_endpoint,
    openlca_status,
    save_openlca_port,
)
from backend.services.project_paths import PROJECT_ROOT
from backend.services.tutorial_browser import (
    TutorialPathError,
    read_tutorial_document,
    resolve_tutorial_asset,
    tutorial_catalog,
)
from backend.settings import load_flat, normalize_gui_lang, upsert_flat


def _web_origins() -> list[str]:
    values = load_flat(PROJECT_ROOT)
    port = (
        os.getenv("GUI_WEB_PORT") or values.get("GUI_WEB_PORT") or "3000"
    ).strip() or "3000"
    return [f"http://127.0.0.1:{port}", f"http://localhost:{port}"]


@asynccontextmanager
async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
    yield
    # Release this process's sessions (and their MCP servers) and disconnect from
    # the project's pi-runtime. The runtime itself is stopped by `npm run stop`.
    await asyncio.to_thread(close_shared_runtime)


app = FastAPI(title="Harness LCA API", version="0.2.0", lifespan=_lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=_web_origins(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(lca_router(PROJECT_ROOT))


class CredentialUpdate(BaseModel):
    provider: str
    api_key: str = Field(min_length=1)


class ModelSelection(BaseModel):
    profile_id: str
    thinking: str | None = None


class ModelTestRequest(BaseModel):
    profile_id: str | None = None
    provider: str | None = None
    model_id: str | None = None


class OAuthLoginStart(BaseModel):
    provider: str
    auth_type: str = "oauth"


class OAuthPromptReply(BaseModel):
    login_id: str
    prompt_id: str
    value: str = ""


class ProviderBaseUrlUpdate(BaseModel):
    provider: str
    base_url: str = ""


class ProviderApiUpdate(BaseModel):
    provider: str
    api: str = ""


class OpenLcaPortUpdate(BaseModel):
    port: int = Field(ge=1, le=65535)


class CustomEndpointDelete(BaseModel):
    profile_id: str = ""
    provider: str
    model_id: str


class CustomEndpointCreate(BaseModel):
    profile_id: str = ""
    provider: str = "custom"
    base_url: str
    api_type: str = "openai-completions"
    model_id: str
    display_name: str = ""
    api_key: str = ""
    set_as_default: bool = False
    previous_profile_id: str = ""
    previous_provider: str = ""
    previous_model_id: str = ""


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/diagnostics/environment")
def diagnostics_environment() -> dict[str, Any]:
    return environment_report(PROJECT_ROOT)


@app.get("/api/lca/openlca")
def read_openlca() -> dict[str, Any]:
    host, port = openlca_endpoint(PROJECT_ROOT)
    return {"id": "openlca", "host": host, "port": port}


@app.get("/api/lca/openlca/status")
def read_openlca_status() -> dict[str, Any]:
    try:
        return openlca_status(PROJECT_ROOT)
    except OSError:
        return {
            "id": "openlca",
            "ok": False,
            "status": "down",
            "message": "无法读取 openLCA 连接状态",
            "database": "",
        }


@app.put("/api/lca/openlca")
def update_openlca_port(body: OpenLcaPortUpdate) -> dict[str, Any]:
    try:
        tool = save_openlca_port(PROJECT_ROOT, body.port)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"tool": tool}


@app.get("/api/models/profiles")
def model_profiles() -> dict[str, Any]:
    return {
        "profiles": load_profiles(PROJECT_ROOT),
        "selected": load_default_model(PROJECT_ROOT),
    }


def _declared_custom_models(project_root: Path, provider: str) -> list[dict[str, Any]]:
    """Models registered for a compatible endpoint (settings / pi-models)."""
    name = (provider or "").strip()
    if not name:
        return []
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in list_custom_endpoints(project_root):
        if str(item.get("provider") or "").strip() != name:
            continue
        model_id = str(item.get("model_id") or "").strip()
        if not model_id or model_id in seen:
            continue
        seen.add(model_id)
        rows.append(
            {
                "id": model_id,
                "name": str(item.get("display_name") or model_id).strip() or model_id,
            }
        )
    return rows


def _provider_catalog(project_root: Path, provider: str) -> dict[str, Any]:
    """Models a connected provider can actually serve right now."""
    declared = _declared_custom_models(project_root, provider)
    cred_dir = project_root / ".local" / "credentials"
    runtime = shared_runtime(project_root)
    try:
        result = runtime.request(
            "models.list_available",
            {
                "provider": provider,
                "credentials_dir": str(cred_dir.resolve()),
            },
            timeout=90.0,
        )
    except Exception as exc:
        if declared:
            return {
                "ok": True,
                "provider": provider,
                "models": declared,
                "message": str(exc),
            }
        return {"ok": False, "provider": provider, "models": [], "message": str(exc)}
    if isinstance(result, dict):
        models = result.get("models") if isinstance(result.get("models"), list) else []
        if models or not declared:
            return {
                "ok": bool(result.get("ok")) or bool(models),
                "provider": provider,
                "models": models,
                "message": str(result.get("message") or ""),
            }
        return {
            "ok": True,
            "provider": provider,
            "models": declared,
            "message": str(result.get("message") or ""),
        }
    if declared:
        return {"ok": True, "provider": provider, "models": declared, "message": ""}
    return {
        "ok": False,
        "provider": provider,
        "models": [],
        "message": "unexpected runtime response",
    }


def _selection_ref(project_root: Path, model_ref: str) -> str:
    """Map a stored profile alias to the provider/model id the catalog uses."""
    text = (model_ref or "").strip()
    if not text:
        return ""
    profile = resolve_model_profile(text, project_root=project_root)
    if profile.provider and profile.model_id:
        return f"{profile.provider}/{profile.model_id}"
    return text


def _accepts_model_ref(project_root: Path, model_ref: str) -> bool:
    chosen = model_ref.strip()
    if not chosen:
        return True
    if chosen in load_profiles(project_root):
        return True
    provider, model_id = chosen.split("/", 1) if "/" in chosen else ("", "")
    if not provider.strip() or not model_id.strip():
        return False
    connected = {str(item.get("id") or "") for item in available_providers(project_root)}
    return provider.strip() in connected


def _connected_models(project_root: Path) -> tuple[list[dict[str, str]], list[str]]:
    """Live models from providers that already have credentials."""
    rows: list[dict[str, str]] = []
    warnings: list[str] = []
    seen: set[str] = set()

    def add_row(
        *,
        provider: str,
        provider_name: str,
        model_id: str,
        label: str,
        reasoning: bool = False,
        thinking_levels: list[str] | None = None,
    ) -> None:
        ref = f"{provider}/{model_id}"
        if not provider or not model_id or ref in seen:
            return
        seen.add(ref)
        row: dict[str, Any] = {
            "id": ref,
            "label": label,
            "provider": provider,
            "provider_name": provider_name,
            "model_id": model_id,
            "reasoning": reasoning,
        }
        if thinking_levels:
            row["thinking_levels"] = thinking_levels
        rows.append(row)

    for item in available_providers(project_root):
        provider = str(item.get("id") or "").strip()
        provider_name = str(item.get("name") or provider)
        if not provider:
            continue
        catalog = _provider_catalog(project_root, provider)
        if not catalog.get("ok"):
            message = str(catalog.get("message") or "无法读取模型")
            warnings.append(f"{provider_name}：{message}")
            for declared in _declared_custom_models(project_root, provider):
                model_id = str(declared.get("id") or "").strip()
                add_row(
                    provider=provider,
                    provider_name=provider_name,
                    model_id=model_id,
                    label=str(declared.get("name") or model_id).strip() or model_id,
                )
            continue
        models = catalog["models"] if isinstance(catalog.get("models"), list) else []
        for model in models:
            if not isinstance(model, dict):
                continue
            model_id = str(model.get("id") or "").strip()
            if not model_id:
                continue
            levels = model.get("thinking_levels")
            thinking = (
                [str(level) for level in levels if str(level).strip()]
                if isinstance(levels, list)
                else None
            )
            add_row(
                provider=provider,
                provider_name=provider_name,
                model_id=model_id,
                label=str(model.get("name") or model_id).strip() or model_id,
                reasoning=bool(model.get("reasoning")),
                thinking_levels=thinking,
            )
    # Always surface saved custom endpoints, even when the live catalog skipped them.
    for endpoint in list_custom_endpoints(project_root):
        provider = str(endpoint.get("provider") or "").strip()
        model_id = str(endpoint.get("model_id") or "").strip()
        add_row(
            provider=provider,
            provider_name=provider,
            model_id=model_id,
            label=str(endpoint.get("display_name") or model_id).strip() or model_id,
        )
    return rows, warnings


@app.get("/api/workflow/models")
def workflow_models() -> dict[str, Any]:
    """Saved default model plus the models connected providers can serve."""
    stored = load_default_model(PROJECT_ROOT)
    models, warnings = _connected_models(PROJECT_ROOT)
    return {
        "default": stored,
        "default_ref": _selection_ref(PROJECT_ROOT, stored),
        "thinking": load_default_thinking(PROJECT_ROOT),
        "models": models,
        "warnings": warnings,
    }


@app.post("/api/models/selection")
def set_model_selection(body: ModelSelection) -> dict[str, str]:
    if not _accepts_model_ref(PROJECT_ROOT, body.profile_id):
        raise HTTPException(status_code=400, detail=f"未知模型：{body.profile_id}")
    if body.thinking is not None:
        try:
            save_default_thinking(PROJECT_ROOT, body.thinking)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    saved = save_default_model(PROJECT_ROOT, body.profile_id)
    return {"profile_id": saved, "thinking": load_default_thinking(PROJECT_ROOT)}


@app.post("/api/models/test")
def test_model_connection(body: ModelTestRequest) -> dict[str, Any]:
    profile_id = (body.profile_id or load_default_model(PROJECT_ROOT)).strip()
    if not profile_id:
        raise HTTPException(status_code=400, detail="尚未选择默认模型")
    profile = resolve_model_profile(profile_id, project_root=PROJECT_ROOT)
    provider = (body.provider or profile.provider).strip()
    model_id = (body.model_id or profile.model_id).strip()
    cred_dir = PROJECT_ROOT / ".local" / "credentials"
    runtime = shared_runtime(PROJECT_ROOT)
    try:
        result = runtime.request(
            "models.test_connection",
            {
                "provider": provider,
                "model_id": model_id,
                "api_type": profile.api_type,
                "base_url": profile.base_url,
                "credentials_dir": str(cred_dir.resolve()),
            },
            timeout=60.0,
        )
    except Exception as exc:
        return {
            "ok": False,
            "message": str(exc),
            "provider": provider,
            "model_id": model_id,
        }
    if isinstance(result, dict):
        return {
            "ok": bool(result.get("ok")),
            "message": str(
                result.get("message") or ("连接成功" if result.get("ok") else "失败")
            ),
            "provider": provider,
            "model_id": model_id,
            "mode": result.get("mode"),
        }
    return {"ok": False, "message": "unexpected runtime response", "provider": provider}


@app.get("/api/models/providers")
def read_available_providers() -> dict[str, Any]:
    return {"providers": available_providers(PROJECT_ROOT)}


@app.get("/api/models/providers/{provider}/models")
def list_provider_models(provider: str) -> dict[str, Any]:
    name = provider.strip()
    if not name:
        raise HTTPException(status_code=400, detail="provider required")
    return _provider_catalog(PROJECT_ROOT, name)


@app.get("/api/credentials/status")
def get_credentials_status() -> dict[str, Any]:
    return {
        "providers": credentials_status(PROJECT_ROOT),
        "catalog": list_provider_catalog(),
        "overrides": provider_overrides_status(PROJECT_ROOT),
    }


@app.post("/api/credentials")
def write_credentials(body: CredentialUpdate) -> dict[str, Any]:
    try:
        info = save_provider_key(PROJECT_ROOT, body.provider, body.api_key)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "status": "saved",
        "provider": body.provider.strip(),
        "info": info,
        "providers": credentials_status(PROJECT_ROOT),
        "overrides": provider_overrides_status(PROJECT_ROOT),
    }


@app.delete("/api/credentials/{provider}")
def delete_credentials(provider: str) -> dict[str, Any]:
    try:
        clear_provider_key(PROJECT_ROOT, provider)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "status": "cleared",
        "provider": provider.strip(),
        "providers": credentials_status(PROJECT_ROOT),
        "overrides": provider_overrides_status(PROJECT_ROOT),
    }


@app.post("/api/credentials/oauth/start")
def oauth_login_start(body: OAuthLoginStart) -> dict[str, Any]:
    try:
        return start_oauth_login(body.provider, auth_type=body.auth_type or "oauth")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/credentials/oauth/{login_id}")
def oauth_login_status(login_id: str) -> dict[str, Any]:
    try:
        return login_status(login_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/credentials/oauth/reply")
def oauth_login_reply(body: OAuthPromptReply) -> dict[str, Any]:
    try:
        return reply_login_prompt(body.login_id, body.prompt_id, body.value)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/api/credentials/oauth/logout")
def oauth_logout(body: OAuthLoginStart) -> dict[str, Any]:
    try:
        return logout_provider(body.provider)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.put("/api/credentials/base-url")
def update_provider_base_url(body: ProviderBaseUrlUpdate) -> dict[str, Any]:
    try:
        url = set_provider_base_url(PROJECT_ROOT, body.provider, body.base_url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "provider": body.provider.strip(),
        "base_url": url,
        "overrides": provider_overrides_status(PROJECT_ROOT),
    }


@app.put("/api/credentials/api-type")
def update_provider_api(body: ProviderApiUpdate) -> dict[str, Any]:
    try:
        api = set_provider_api(PROJECT_ROOT, body.provider, body.api)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "provider": body.provider.strip(),
        "api": api,
        "overrides": provider_overrides_status(PROJECT_ROOT),
    }


@app.get("/api/models/custom-endpoints")
def read_custom_endpoints() -> dict[str, Any]:
    return {"endpoints": list_custom_endpoints(PROJECT_ROOT)}


@app.post("/api/models/custom-endpoint")
def create_custom_endpoint(body: CustomEndpointCreate) -> dict[str, Any]:
    try:
        endpoint = save_custom_endpoint(
            PROJECT_ROOT,
            provider=body.provider,
            base_url=body.base_url,
            api=body.api_type,
            model_id=body.model_id,
            api_key=body.api_key,
            display_name=body.display_name,
            previous_provider=body.previous_provider,
            previous_model_id=body.previous_model_id,
        )
        profile_id = allocate_profile_id(
            PROJECT_ROOT,
            body.provider,
            body.model_id,
            preferred=body.profile_id,
            keep=body.previous_profile_id,
        )
        profile = upsert_local_profile(
            PROJECT_ROOT,
            profile_id,
            {
                "display_name": body.display_name or profile_id,
                "provider": body.provider,
                "model_id": body.model_id,
                "api_type": body.api_type,
                "base_url": body.base_url,
            },
        )
        previous_profile = body.previous_profile_id.strip()
        if previous_profile and previous_profile != profile_id:
            delete_local_profile(PROJECT_ROOT, previous_profile)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if body.set_as_default:
        save_default_model(PROJECT_ROOT, profile_id)
    return {
        "status": "saved",
        "profile_id": profile_id,
        "endpoint": endpoint,
        "profile": profile,
        "profiles": load_profiles(PROJECT_ROOT),
        "overrides": provider_overrides_status(PROJECT_ROOT),
        "endpoints": list_custom_endpoints(PROJECT_ROOT),
    }


@app.delete("/api/models/custom-endpoint")
def remove_custom_endpoint(body: CustomEndpointDelete) -> dict[str, Any]:
    try:
        delete_custom_endpoint(
            PROJECT_ROOT,
            provider=body.provider,
            model_id=body.model_id,
            profile_id=body.profile_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "status": "deleted",
        "profiles": load_profiles(PROJECT_ROOT),
        "overrides": provider_overrides_status(PROJECT_ROOT),
        "endpoints": list_custom_endpoints(PROJECT_ROOT),
    }


@app.get("/api/tutorial/catalog")
def read_tutorial_catalog() -> dict[str, Any]:
    return tutorial_catalog(PROJECT_ROOT)


@app.get("/api/tutorial/document")
def read_tutorial_file(path: str) -> dict[str, str]:
    try:
        return read_tutorial_document(PROJECT_ROOT, path)
    except TutorialPathError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="document not found") from exc


@app.get("/api/tutorial/asset")
def read_tutorial_asset(path: str) -> FileResponse:
    try:
        asset = resolve_tutorial_asset(PROJECT_ROOT, path)
    except TutorialPathError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="asset not found") from exc
    return FileResponse(asset)


@app.get("/api/settings/env")
def read_env_keys() -> dict[str, str]:
    return load_flat(PROJECT_ROOT)


@app.get("/api/settings/locale")
def read_locale() -> dict[str, str]:
    values = load_flat(PROJECT_ROOT)
    return {"lang": normalize_gui_lang(values.get("GUI_LANG") or "zh")}


class LocaleUpdate(BaseModel):
    lang: str


@app.put("/api/settings/locale")
def write_locale(body: LocaleUpdate) -> dict[str, str]:
    lang = normalize_gui_lang(body.lang)
    upsert_flat(PROJECT_ROOT, {"GUI_LANG": lang})
    return {"lang": lang}
