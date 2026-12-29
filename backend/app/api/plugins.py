from fastapi import APIRouter, HTTPException, Depends
from pydantic import BaseModel
from typing import List, Dict, Any, Optional
from app.core.dependencies import get_current_user, require_superuser
from app.models.user import User
from app.services.plugin_manager import get_plugin_manager

router = APIRouter()

@router.get('/list')
async def list_plugins(current_user: User = Depends(get_current_user)):
    mgr = get_plugin_manager()
    return {"plugins": mgr.list_plugins(), "available": mgr.discover_plugins()}

@router.post('/load/{plugin_name}')
async def load_plugin(plugin_name: str, current_user: User = Depends(require_superuser)):
    mgr = get_plugin_manager()
    try:
        info = mgr.load_plugin(plugin_name)
        return info.to_dict()
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))

@router.post('/unload/{plugin_name}')
async def unload_plugin(plugin_name: str, current_user: User = Depends(require_superuser)):
    mgr = get_plugin_manager()
    try:
        ok = mgr.unload_plugin(plugin_name)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if ok:
        return {"status": "unloaded", "plugin": plugin_name}
    raise HTTPException(status_code=404, detail=f"Plugin '{plugin_name}' not loaded")

@router.post('/enable/{plugin_name}')
async def enable_plugin(plugin_name: str, current_user: User = Depends(require_superuser)):
    mgr = get_plugin_manager()
    try:
        ok = mgr.enable_plugin(plugin_name)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if ok:
        return {"status": "enabled", "plugin": plugin_name}
    raise HTTPException(status_code=404, detail=f"Plugin '{plugin_name}' not found")

@router.post('/disable/{plugin_name}')
async def disable_plugin(plugin_name: str, current_user: User = Depends(require_superuser)):
    mgr = get_plugin_manager()
    try:
        ok = mgr.disable_plugin(plugin_name)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if ok:
        return {"status": "disabled", "plugin": plugin_name}
    raise HTTPException(status_code=404, detail=f"Plugin '{plugin_name}' not found")

# Hook execution runs loaded plugin code: superuser-only, like load/unload.
@router.post('/hook/{hook_name}')
async def execute_hook(hook_name: str, current_user: User = Depends(require_superuser)):
    mgr = get_plugin_manager()
    try:
        results = mgr.execute_hook(hook_name)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"hook": hook_name, "results": results}
