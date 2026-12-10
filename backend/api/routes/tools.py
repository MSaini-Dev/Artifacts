"""Tools API endpoints."""

from fastapi import APIRouter

from ..shared import (
    HTTPException,
    _find_main_func,
    _load_module,
    create_tool,
    delete_tool_file,
    get_tool_source,
    list_agent_profiles,
    load_registry,
    remove_tool_from_agent_profiles,
    set_tool_agent_assignments,
    time,
    update_tool_enabled,
    update_tool_source,
)

from ..schemas import (
    ToolAgentAssignmentRequest,
    ToolCreateRequest,
    ToolEnabledRequest,
    ToolExecuteRequest,
    ToolSourceRequest,
)


router = APIRouter()

@router.get("/api/tools")
def list_tools():
    registry = load_registry(force=True)
    tools = registry.get("tools", {})
    profiles = list_agent_profiles()
    for info in tools.values():
        if isinstance(info, dict):
            info.setdefault("enabled", True)
    for tool_name, info in tools.items():
        if not isinstance(info, dict):
            continue
        info["assigned_agents"] = [
            {"id": profile["id"], "name": profile["name"]}
            for profile in profiles
            if profile["tool_names"] == ["*"] or tool_name in profile["tool_names"]
        ]
    return tools


@router.get("/api/tools/{tool_name}/source")
def read_tool_source(tool_name: str):
    try:
        return get_tool_source(tool_name)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"Tool '{tool_name}' not found in registry")
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/api/tools/{tool_name}/source")
def write_tool_source(tool_name: str, req: ToolSourceRequest):
    try:
        return update_tool_source(tool_name, req.content)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"Tool '{tool_name}' not found in registry")
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/api/tools/{tool_name}/agents")
def assign_tool_agents(tool_name: str, req: ToolAgentAssignmentRequest):
    try:
        profiles = set_tool_agent_assignments(tool_name, req.agent_ids)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=f"Unknown tool or agent: {exc}") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "success": True,
        "assigned_agents": [
            {"id": profile["id"], "name": profile["name"]}
            for profile in profiles
            if profile["tool_names"] == ["*"] or tool_name in profile["tool_names"]
        ],
    }


@router.delete("/api/tools/{tool_name}")
def remove_tool(tool_name: str):
    try:
        result = delete_tool_file(tool_name)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"Tool '{tool_name}' not found in registry")
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    for deleted_name in result["deleted_tools"]:
        remove_tool_from_agent_profiles(deleted_name)
    return result


@router.put("/api/tools/{tool_name}/enabled")
def set_tool_enabled(tool_name: str, req: ToolEnabledRequest):
    try:
        return update_tool_enabled(tool_name, req.enabled)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"Tool '{tool_name}' not found in registry")


@router.post("/api/tools/execute")
def execute_tool_manually(req: ToolExecuteRequest):
    """Execute a registered tool directly with provided arguments."""
    registry = load_registry()
    tools = registry.get("tools", {})
    tool_info = tools.get(req.tool_name)

    if not tool_info:
        raise HTTPException(status_code=404, detail=f"Tool '{req.tool_name}' not found in registry")

    start_time = time.perf_counter()
    try:
        module = _load_module(tool_info["path"], tool_info["module"])
        func_name = tool_info.get("function")
        func = getattr(module, func_name, None) if func_name else _find_main_func(module)
        if func is None:
            raise ValueError(f"No executable function found for tool {req.tool_name}")

        result = func(**req.arguments)
        duration_ms = round((time.perf_counter() - start_time) * 1000, 2)

        return {
            "success": True,
            "tool_name": req.tool_name,
            "duration_ms": duration_ms,
            "result": result,
            "error": None,
        }
    except Exception as e:
        duration_ms = round((time.perf_counter() - start_time) * 1000, 2)
        return {
            "success": False,
            "tool_name": req.tool_name,
            "duration_ms": duration_ms,
            "result": None,
            "error": str(e),
        }


@router.post("/api/tools/create")
def create_new_tool(req: ToolCreateRequest):
    """Create a new tool script in backend/tools/ and reload the registry."""
    if req.mode != "x":
        raise HTTPException(status_code=400, detail="Creating a tool cannot overwrite an existing file.")
    res = create_tool(file_name=req.file_name, content=req.content, mode=req.mode)
    if not res.get("success"):
        raise HTTPException(status_code=400, detail=res.get("error"))
    return res

__all__ = [
    "list_tools",
    "read_tool_source",
    "write_tool_source",
    "assign_tool_agents",
    "remove_tool",
    "set_tool_enabled",
    "execute_tool_manually",
    "create_new_tool",
]
