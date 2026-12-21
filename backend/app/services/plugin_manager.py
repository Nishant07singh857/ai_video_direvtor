"""
PluginManager — discovers, loads, registers, and manages editor plugins.
Plugins are Python modules in a `plugins/` directory, each with a manifest dict.
"""
import importlib
import importlib.util
import logging
import os
import re
from pathlib import Path
from typing import Dict, List, Any, Optional

logger = logging.getLogger(__name__)

# Plugin manifest schema: {"name": str, "version": str, "description": str, "author": str, "hooks": list[str]}

class PluginInfo:
    def __init__(self, name: str, version: str, description: str, author: str, hooks: List[str], module: Any, enabled: bool = True):
        self.name = name
        self.version = version
        self.description = description
        self.author = author
        self.hooks = hooks
        self.module = module
        self.enabled = enabled

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "version": self.version,
            "description": self.description,
            "author": self.author,
            "hooks": self.hooks,
            "enabled": self.enabled,
        }


class PluginManager:
    def __init__(self, plugins_dir: str = "plugins"):
        self._plugins: Dict[str, PluginInfo] = {}
        target = Path(plugins_dir)
        if not target.is_absolute():
            repo_target = Path(__file__).resolve().parents[3] / plugins_dir
            if repo_target.exists():
                target = repo_target
            elif (Path.cwd() / plugins_dir).exists():
                target = Path.cwd() / plugins_dir
            elif (Path.cwd().parent / plugins_dir).exists():
                target = Path.cwd().parent / plugins_dir
            else:
                target = repo_target
        self._plugins_dir = target
        self._plugins_dir.mkdir(parents=True, exist_ok=True)

    def discover_plugins(self) -> List[str]:
        """Scan plugins directory for Python modules with MANIFEST dict."""
        discovered = []
        if not self._plugins_dir.exists():
            return discovered
        for entry in self._plugins_dir.iterdir():
            if entry.is_file() and entry.suffix == '.py' and entry.stem != '__init__':
                discovered.append(entry.stem)
            elif entry.is_dir() and (entry / '__init__.py').exists():
                discovered.append(entry.name)
        return discovered

    @staticmethod
    def _validate_name(plugin_name: str) -> str:
        # Plugin names are bare module names. Without this, "../.." path
        # segments let any authenticated user load (execute) an arbitrary
        # .py file on disk.
        if not re.fullmatch(r"[A-Za-z0-9_-]+", plugin_name or ""):
            raise ValueError(f"Invalid plugin name '{plugin_name}'")
        return plugin_name

    def load_plugin(self, plugin_name: str) -> PluginInfo:
        """Load a plugin by name from plugins directory."""
        plugin_name = self._validate_name(plugin_name)
        py_file = self._plugins_dir / f"{plugin_name}.py"
        pkg_dir = self._plugins_dir / plugin_name / '__init__.py'
        
        if py_file.exists():
            spec = importlib.util.spec_from_file_location(f"plugins.{plugin_name}", str(py_file))
        elif pkg_dir.exists():
            spec = importlib.util.spec_from_file_location(f"plugins.{plugin_name}", str(pkg_dir))
        else:
            raise FileNotFoundError(f"Plugin '{plugin_name}' not found in {self._plugins_dir}")

        if spec is None or spec.loader is None:
            raise ValueError(f"Could not load spec for plugin '{plugin_name}'")

        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)

        manifest = getattr(module, 'MANIFEST', None)
        if not manifest or not isinstance(manifest, dict):
            raise ValueError(f"Plugin '{plugin_name}' missing MANIFEST dict")

        info = PluginInfo(
            name=manifest.get('name', plugin_name),
            version=manifest.get('version', '0.0.1'),
            description=manifest.get('description', ''),
            author=manifest.get('author', 'unknown'),
            hooks=manifest.get('hooks', []),
            module=module,
            enabled=True,
        )
        self._plugins[plugin_name] = info
        logger.info("Loaded plugin: %s v%s", info.name, info.version)
        return info

    def unload_plugin(self, plugin_name: str) -> bool:
        plugin_name = self._validate_name(plugin_name)
        if plugin_name in self._plugins:
            del self._plugins[plugin_name]
            return True
        return False

    def get_plugin(self, plugin_name: str) -> Optional[PluginInfo]:
        return self._plugins.get(plugin_name)

    def list_plugins(self) -> List[Dict[str, Any]]:
        return [p.to_dict() for p in self._plugins.values()]

    def enable_plugin(self, plugin_name: str) -> bool:
        plugin_name = self._validate_name(plugin_name)
        p = self._plugins.get(plugin_name)
        if p:
            p.enabled = True
            return True
        return False

    def disable_plugin(self, plugin_name: str) -> bool:
        plugin_name = self._validate_name(plugin_name)
        p = self._plugins.get(plugin_name)
        if p:
            p.enabled = False
            return True
        return False

    def execute_hook(self, hook_name: str, **kwargs) -> List[Any]:
        """Execute a named hook across all enabled plugins that support it."""
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", hook_name or ""):
            raise ValueError(f"Invalid hook name '{hook_name}'")
        results = []
        for name, plugin in self._plugins.items():
            if not plugin.enabled:
                continue
            if hook_name in plugin.hooks:
                hook_fn = getattr(plugin.module, hook_name, None)
                if hook_fn and callable(hook_fn):
                    try:
                        result = hook_fn(**kwargs)
                        results.append({"plugin": name, "result": result})
                    except Exception as e:
                        logger.error("Plugin %s hook %s failed: %s", name, hook_name, e)
                        results.append({"plugin": name, "error": str(e)})
        return results


_manager: Optional[PluginManager] = None

def get_plugin_manager() -> PluginManager:
    global _manager
    if _manager is None:
        _manager = PluginManager()
    return _manager
