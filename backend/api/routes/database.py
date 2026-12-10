"""Database API endpoints."""

from fastapi import APIRouter

from ..shared import (
    HTTPException,
    datetime,
    get_connection,
    init_database,
    init_logging_schema,
    load_registry,
    os,
    update_api_keys,
)

from ..schemas import (
    APIKeyCreate,
    APIKeyUpdate,
    ModelCreate,
    ModelUpdate,
    ProviderCreate,
    ProviderUpdate,
)


router = APIRouter()

@router.get("/api/stats")
def get_system_stats():
    init_database()
    init_logging_schema()
    with get_connection() as conn:
        providers_count = conn.execute("SELECT COUNT(*) FROM providers").fetchone()[0]
        models_count = conn.execute("SELECT COUNT(*) FROM models").fetchone()[0]
        keys_count = conn.execute("SELECT COUNT(*) FROM api_keys").fetchone()[0]
        active_models = conn.execute("SELECT COUNT(*) FROM models WHERE status='active'").fetchone()[0]
        convs_count = conn.execute("SELECT COUNT(*) FROM Conversation").fetchone()[0]

    registry = load_registry()
    tools_count = len(registry.get("tools", {}))

    return {
        "providers_count": providers_count,
        "models_count": models_count,
        "keys_count": keys_count,
        "active_models": active_models,
        "tools_count": tools_count,
        "conversations_count": convs_count,
    }


@router.get("/api/providers")
def list_providers():
    with get_connection() as conn:
        rows = conn.execute("SELECT * FROM providers ORDER BY id ASC").fetchall()
        return [dict(r) for r in rows]


@router.post("/api/providers")
def add_provider(p: ProviderCreate):
    now = datetime.now().isoformat()
    with get_connection() as conn:
        try:
            cursor = conn.execute(
                """
                INSERT INTO providers (name, base_url, status, rate_limit, created_at, last_modify)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (p.name.strip(), p.base_url.strip(), p.status, p.rate_limit, now, now),
            )
            conn.commit()
            return {"success": True, "id": cursor.lastrowid}
        except Exception as e:
            raise HTTPException(status_code=400, detail=str(e))


@router.put("/api/providers/{provider_id}")
def update_provider(provider_id: int, p: ProviderUpdate):
    fields = []
    params = []
    now = datetime.now().isoformat()

    if p.name is not None:
        fields.append("name = ?")
        params.append(p.name.strip())
    if p.base_url is not None:
        fields.append("base_url = ?")
        params.append(p.base_url.strip())
    if p.status is not None:
        fields.append("status = ?")
        params.append(p.status)
    if p.rate_limit is not None:
        fields.append("rate_limit = ?")
        params.append(p.rate_limit)

    fields.append("last_modify = ?")
    params.append(now)
    params.append(provider_id)

    with get_connection() as conn:
        conn.execute(f"UPDATE providers SET {', '.join(fields)} WHERE id = ?", params)
        conn.commit()
    return {"success": True}


@router.delete("/api/providers/{provider_id}")
def delete_provider(provider_id: int):
    with get_connection() as conn:
        conn.execute("DELETE FROM providers WHERE id = ?", (provider_id,))
        conn.commit()
    return {"success": True}


@router.get("/api/models")
def list_models():
    with get_connection() as conn:
        rows = conn.execute("""
            SELECT m.*, p.name as provider_name 
            FROM models m
            JOIN providers p ON m.provider_id = p.id
            ORDER BY m.id ASC
        """).fetchall()
        return [dict(r) for r in rows]


@router.post("/api/models")
def add_model(m: ModelCreate):
    now = datetime.now().isoformat()
    with get_connection() as conn:
        try:
            cursor = conn.execute(
                """
                INSERT INTO models (
                    provider_id, name, status, preference, model_size, context_window,
                    RPM, RPD, TPM, TPD, disabled_reason, rate_limit, created_at, last_modify
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    m.provider_id, m.name.strip(), m.status, m.preference, m.model_size, m.context_window,
                    m.RPM, m.RPD, m.TPM, m.TPD, m.disabled_reason, m.rate_limit, now, now
                ),
            )
            conn.commit()
            return {"success": True, "id": cursor.lastrowid}
        except Exception as e:
            raise HTTPException(status_code=400, detail=str(e))


@router.put("/api/models/{model_id}")
def update_model(model_id: int, m: ModelUpdate):
    fields = []
    params = []
    now = datetime.now().isoformat()

    for k, v in m.dict(exclude_unset=True).items():
        fields.append(f"{k} = ?")
        params.append(v)

    fields.append("last_modify = ?")
    params.append(now)
    params.append(model_id)

    with get_connection() as conn:
        conn.execute(f"UPDATE models SET {', '.join(fields)} WHERE id = ?", params)
        conn.commit()
    return {"success": True}


@router.delete("/api/models/{model_id}")
def delete_model(model_id: int):
    with get_connection() as conn:
        conn.execute("DELETE FROM models WHERE id = ?", (model_id,))
        conn.commit()
    return {"success": True}


@router.get("/api/api-keys")
def list_api_keys():
    update_api_keys()
    with get_connection() as conn:
        rows = conn.execute("""
            SELECT k.*, p.name as provider_name
            FROM api_keys k
            JOIN providers p ON k.provider_id = p.id
            ORDER BY k.id ASC
        """).fetchall()
        res = []
        for r in rows:
            d = dict(r)
            env_key = d.get("env_key")
            d["env_configured"] = bool(os.environ.get(env_key) or os.environ.get("LLM_" + env_key) or os.environ.get(env_key.replace("LLM_", "")))
            res.append(d)
        return res


@router.post("/api/api-keys")
def add_api_key(k: APIKeyCreate):
    now = datetime.now().isoformat()
    with get_connection() as conn:
        try:
            cursor = conn.execute(
                """
                INSERT INTO api_keys (provider_id, unique_name, env_key, status, rate_limit, disabled_reason, created_at, last_modify)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (k.provider_id, k.unique_name.strip(), k.env_key.strip(), k.status, k.rate_limit, k.disabled_reason, now, now),
            )
            conn.commit()
            return {"success": True, "id": cursor.lastrowid}
        except Exception as e:
            raise HTTPException(status_code=400, detail=str(e))


@router.put("/api/api-keys/{key_id}")
def update_api_key(key_id: int, k: APIKeyUpdate):
    fields = []
    params = []
    now = datetime.now().isoformat()

    for field, val in k.dict(exclude_unset=True).items():
        fields.append(f"{field} = ?")
        params.append(val)

    fields.append("last_modify = ?")
    params.append(now)
    params.append(key_id)

    with get_connection() as conn:
        conn.execute(f"UPDATE api_keys SET {', '.join(fields)} WHERE id = ?", params)
        conn.commit()
    return {"success": True}


@router.delete("/api/api-keys/{key_id}")
def delete_api_key(key_id: int):
    with get_connection() as conn:
        conn.execute("DELETE FROM api_keys WHERE id = ?", (key_id,))
        conn.commit()
    return {"success": True}

@router.get("/api/database/flow-tables")
def get_flow_database_tables():
    """Return the exact orchestration tables used by the Flow page."""
    init_database()
    init_logging_schema()
    table_names = [
        "Interaction",
        "Brain_Log",
        "Router_Log",
        "API_Call_Log",
        "Recovery_Log",
        "Recovery_Rule",
        "Tool_Execution",
        "Agent",
        "Agent_Tool",
        "Tools",
        "providers",
        "models",
        "api_keys",
    ]
    with get_connection() as conn:
        tables = {}
        for table_name in table_names:
            exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
                (table_name,),
            ).fetchone()
            if not exists:
                continue
            columns = [
                row["name"]
                for row in conn.execute(f'PRAGMA table_info("{table_name}")').fetchall()
            ]
            rows = conn.execute(
                f'Select * FROM "{table_name}" LIMIT 500'
            ).fetchall()
            tables[table_name] = {
                "cols": columns,
                "rows": [list(row) for row in rows],
            }

        # Include the lowercase schema mirror where the runtime writes it.
        for table_name in (
            "conversations",
            "interactions",
            "iterations",
            "api_call_logs",
            "api_http_logs",
            "tool_execution_logs",
            "api_response_parser_logs",
            "routes",
            "agents",
            "agent_tools",
            "tools",
        ):
            exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
                (table_name,),
            ).fetchone()
            if not exists:
                continue
            columns = [
                row["name"]
                for row in conn.execute(f'PRAGMA table_info("{table_name}")').fetchall()
            ]
            rows = conn.execute(
                f'Select * FROM "{table_name}" LIMIT 500'
            ).fetchall()
            tables[table_name] = {
                "cols": columns,
                "rows": [list(row) for row in rows],
            }
        return tables

__all__ = [
    "get_system_stats",
    "list_providers",
    "add_provider",
    "update_provider",
    "delete_provider",
    "list_models",
    "add_model",
    "update_model",
    "delete_model",
    "list_api_keys",
    "add_api_key",
    "update_api_key",
    "delete_api_key",
    "get_flow_database_tables",
]
