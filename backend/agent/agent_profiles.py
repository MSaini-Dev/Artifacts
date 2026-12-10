"""Persistent agent profile storage shared by the API and chat runner."""

import json
import uuid
from typing import Any, Dict, List, Optional

from backend.agent.brain_langchain.api_manager.sqlite_logger import get_db_connection
from backend.tools.features import load_registry

DEFAULT_AGENT_SYSTEM_PROMPT = """You are Arya, the coordinator. Delegate with exactly one call_agent request when tools are needed. Choose the specialist by scope: Machine for host operations, Self Update for this repository, Google Cloud for Workspace, Web Researcher for research. Include known IDs, paths, constraints and the desired result. Ask only for missing information the specialist cannot discover.

## Available agents
<DYNAMIC PROMPT>

Ask for verified results. Use a direct tool for one action, a batch tool when it fits, and run_script for several dependent tool calls the specialist can safely compose. Tool responses contain status_code, message and data. Treat 207 as partial and retry only failed items when safe. Report unresolved failures and approval or authentication blocks accurately. Use saved progress on continue and stop on request. Reply in the user's language."""


DEFAULT_MACHINE_SYSTEM_PROMPT = """Manage the host with assigned tools. Inspect targets before changes. Respect approvals and report verified outcomes."""
DEFAULT_SELF_UPDATE_SYSTEM_PROMPT = """Maintain Arya's repository using repository tools. Preserve unrelated work. Inspect before editing and use approved validation commands. Stay within the repository."""
DEFAULT_WEB_RESEARCHER_SYSTEM_PROMPT = """Research using assigned tools. Prefer credible sources, cite verified URLs, and distinguish evidence from inference."""
DEFAULT_GOOGLE_CLOUD_SYSTEM_PROMPT = """Work in the connected Google account. For Drive use find_drive_folders when locating folders by name or parent; its name parameter is plain text, not Drive query syntax. Use drive_find with a plain name fragment to find any item or with folder_id to list children, then drive_download with file IDs and an allowed destination. On Google authentication failure, call refresh_google_workspace_token once. After successful refresh retry reads only. Report any remaining auth error verbatim."""
DEFAULT_BROWSER_SYSTEM_PROMPT = """Navigate first, inspect page content before interacting, and verify outcomes from browser results. Close the browser when requested."""
DEFAULT_MUSIC_SYSTEM_PROMPT = """Manage the local music library and playlists with assigned tools. Report exact IDs, titles and files. Ask for missing language or tags when needed."""


def _enabled_tool_names_by_module(module_names: set) -> List[str]:
    tools = load_registry(force=True).get("tools", {})
    return sorted(
        name
        for name, info in tools.items()
        if isinstance(info, dict)
        and info.get("module") in module_names
        and info.get("status") == "valid"
        and info.get("enabled", True) is not False
    )


def _machine_tool_names() -> List[str]:
    names = _enabled_tool_names_by_module({
        "backend.tools.execute_command",
        "backend.tools.file_ops",
        "backend.tools.machine_terminal",
        "backend.tools.machine_files",
        "backend.tools.machine_system",
        "backend.tools.undo_tool",
    })
    # Keep the general file tools on Machine's read/safe-create surface. The
    # gateway still asks before sensitive operations, but profile scope should
    # not expose arbitrary overwrite, move, or delete capabilities by default.
    safe_file_ops = {"read_file", "list_dir", "file_info", "search_files", "create_directory"}
    registry_tools = load_registry(force=True).get("tools", {})
    return [
        name
        for name in names
        if registry_tools.get(name, {}).get("module") != "backend.tools.file_ops"
        or name in safe_file_ops
    ]


def _self_update_tool_names() -> List[str]:
    return _enabled_tool_names_by_module({"backend.tools.self_update"})


def _web_research_tool_names() -> List[str]:
    return _enabled_tool_names_by_module({"backend.tools.dense_web_search"})


def _browser_tool_names() -> List[str]:
    return _enabled_tool_names_by_module({"backend.tools.browser_tools"})


def _google_service_tool_names() -> List[str]:
    tools = load_registry(force=True).get("tools", {})
    service_terms = ("google", "gmail", "drive", "calendar", "gcs", "storage", "sheet")
    return sorted(
        name
        for name, info in tools.items()
        if isinstance(info, dict)
        and (
            info.get("module") == "backend.tools.google_workspace"
            or any(term in name.lower() for term in service_terms)
        )
        and name != "get_drive_service"
        and info.get("status") == "valid"
        and info.get("enabled", True) is not False
    )


def ensure_agent_profile_schema() -> None:
    with get_db_connection() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS Agent_Profile (
                ID TEXT PRIMARY KEY,
                Name TEXT NOT NULL,
                Description TEXT NOT NULL,
                System_Prompt TEXT NOT NULL,
                Tool_Names TEXT NOT NULL,
                Profile_Photo TEXT,
                Is_Built_In INTEGER NOT NULL DEFAULT 0,
                Created_At TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                Updated_At TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        existing_cols = {
            col[1] for col in conn.execute("PRAGMA table_info(Agent_Profile)").fetchall()
        }
        if "Pinned_Tools" not in existing_cols:
            conn.execute("ALTER TABLE Agent_Profile ADD COLUMN Pinned_Tools TEXT DEFAULT '[]'")
        if "Prompt_Version" not in existing_cols:
            conn.execute("ALTER TABLE Agent_Profile ADD COLUMN Prompt_Version INTEGER DEFAULT 1")
        if "Is_User_Modified" not in existing_cols:
            conn.execute("ALTER TABLE Agent_Profile ADD COLUMN Is_User_Modified INTEGER DEFAULT 0")

        conn.execute(
            """
            INSERT OR IGNORE INTO Agent_Profile
                (ID, Name, Description, System_Prompt, Tool_Names, Is_Built_In, Pinned_Tools, Prompt_Version)
            VALUES (?, ?, ?, ?, ?, 1, '[]', 2)
            """,
            (
                "assistant",
                "Arya",
                "Coordinates work through scoped Machine, Self Update, Web Researcher, and Google Cloud specialists.",
                DEFAULT_AGENT_SYSTEM_PROMPT,
                json.dumps([]),
            ),
        )

        legacy_coder = conn.execute(
            "SELECT System_Prompt FROM Agent_Profile WHERE ID = ? AND Is_Built_In = 1",
            ("coder",),
        ).fetchone()
        machine = conn.execute(
            "SELECT ID FROM Agent_Profile WHERE ID = ? AND Is_Built_In = 1",
            ("machine",),
        ).fetchone()
        if legacy_coder and not machine:
            conn.execute(
                """
                UPDATE Agent_Profile
                SET ID = ?, Name = ?, Description = ?, System_Prompt = ?, Tool_Names = ?,
                    Pinned_Tools = ?, Prompt_Version = 2, Updated_At = CURRENT_TIMESTAMP
                WHERE ID = ? AND Is_Built_In = 1
                """,
                (
                    "machine",
                    "Machine",
                    "Operates Arya's host laptop: terminal/PowerShell, filesystem, processes, installed applications, and system utilities.",
                    DEFAULT_MACHINE_SYSTEM_PROMPT,
                    json.dumps(_machine_tool_names()),
                    json.dumps(["machine_terminal_run", "machine_read_file", "machine_write_file", "machine_list_dir"]),
                    "coder",
                ),
            )

        built_in_profiles = [
            (
                "machine",
                "Machine",
                "Operates Arya's host laptop: terminal/PowerShell, filesystem, processes, installed applications, and system utilities.",
                DEFAULT_MACHINE_SYSTEM_PROMPT,
                _machine_tool_names(),
                ["machine_terminal_run", "machine_read_file", "machine_write_file", "machine_list_dir", "machine_file_info"],
            ),
            (
                "self_update",
                "Self Update",
                "Maintains Arya's own source code in its project repository, including source, tests, debugging, and code validation.",
                DEFAULT_SELF_UPDATE_SYSTEM_PROMPT,
                _self_update_tool_names(),
                ["read_file", "replace_in_file", "create_directory", "list_dir"],
            ),
            (
                "web_researcher",
                "Web Researcher",
                "Researches web topics using the available search tools.",
                DEFAULT_WEB_RESEARCHER_SYSTEM_PROMPT,
                _web_research_tool_names(),
                ["dense_web_search"],
            ),
            (
                "google_cloud",
                "Google Cloud",
                "Works with registered Google Drive, Gmail, Sheets, and Tasks tools.",
                DEFAULT_GOOGLE_CLOUD_SYSTEM_PROMPT,
                _google_service_tool_names(),
                [
                    "find_drive_folders",
                    "drive_find",
                    "drive_download",
                    "list_tasks",
                    "manage_tasklists",
                    "refresh_google_workspace_token",
                ],
            ),
            (
                "browser",
                "Browser",
                "Drives a real visible browser on the host laptop to navigate websites, click elements, fill forms, extract page content, and capture screenshots.",
                DEFAULT_BROWSER_SYSTEM_PROMPT,
                _browser_tool_names(),
                ["browser_open", "browser_navigate", "browser_click", "browser_type", "browser_get_text", "browser_screenshot"],
            ),
            (
                "music",
                "Music",
                "Downloads audio from YouTube with quality selection, manages the local song library (library.csv), and creates/manages playlists.",
                DEFAULT_MUSIC_SYSTEM_PROMPT,
                [
                    "music_download",
                    "music_list_songs",
                    "music_search",
                    "music_add_tags",
                    "music_update_metadata",
                    "music_create_playlist",
                    "music_add_to_playlist",
                    "music_remove_from_playlist",
                    "music_list_playlists",
                    "music_show_playlist",
                    "music_rename_playlist",
                    "music_delete_playlist",
                ],
                [
                    "music_download",
                    "music_list_songs",
                    "music_search",
                    "music_add_tags",
                    "music_create_playlist",
                    "music_add_to_playlist",
                    "music_show_playlist",
                    "music_list_playlists",
                ],
            ),
        ]
        for profile_id, name, description, prompt, tool_names, pinned_tools in built_in_profiles:
            conn.execute(
                """
                INSERT OR IGNORE INTO Agent_Profile
                    (ID, Name, Description, System_Prompt, Tool_Names, Is_Built_In, Pinned_Tools, Prompt_Version)
                VALUES (?, ?, ?, ?, ?, 1, ?, 2)
                """,
                (profile_id, name, description, prompt, json.dumps(tool_names), json.dumps(pinned_tools)),
            )

        # Arya is the coordinator, not an operational agent.
        assistant = conn.execute(
            "SELECT Name, Tool_Names, Description, System_Prompt FROM Agent_Profile WHERE ID = ? AND Is_Built_In = 1",
            ("assistant",),
        ).fetchone()
        if assistant:
            if assistant["Name"] != "Arya":
                conn.execute(
                    "UPDATE Agent_Profile SET Name = ?, Updated_At = CURRENT_TIMESTAMP WHERE ID = ?",
                    ("Arya", "assistant"),
                )
            try:
                assistant_tools = json.loads(assistant["Tool_Names"])
            except (TypeError, json.JSONDecodeError):
                assistant_tools = []
            if assistant_tools != []:
                conn.execute(
                    """
                    UPDATE Agent_Profile
                    SET Tool_Names = ?, Updated_At = CURRENT_TIMESTAMP
                    WHERE ID = ?
                    """,
                    (json.dumps([]), "assistant"),
                )
            if assistant["Description"] in {
                "Default autonomous coding assistant with access to all enabled tools.",
                "Coordinates work through scoped Coder, Web Researcher, and Google Cloud specialists.",
            }:
                conn.execute(
                    """
                    UPDATE Agent_Profile
                    SET Description = ?, System_Prompt = ?, Updated_At = CURRENT_TIMESTAMP
                    WHERE ID = ?
                    """,
                    (
                        "Coordinates work through scoped Machine, Self Update, Web Researcher, and Google Cloud specialists.",
                        DEFAULT_AGENT_SYSTEM_PROMPT,
                        "assistant",
                    ),
                )

        enabled_names = {
            name
            for name, info in load_registry(force=True).get("tools", {}).items()
            if isinstance(info, dict)
            and info.get("status") == "valid"
            and info.get("enabled", True) is not False
        }
        for profile_id, _, _, _, scoped_names, *_ in built_in_profiles:
            row = conn.execute(
                "SELECT Tool_Names FROM Agent_Profile WHERE ID = ? AND Is_Built_In = 1",
                (profile_id,),
            ).fetchone()
            if not row:
                continue
            try:
                assigned_names = json.loads(row["Tool_Names"])
            except (TypeError, json.JSONDecodeError):
                assigned_names = []
            try:
                if not isinstance(assigned_names, list) or assigned_names == ["*"]:
                    assigned_names = []
                    needs_refresh = True
                    refresh_scoped_tools = True
                else:
                    refresh_scoped_tools = bool(set(assigned_names) - enabled_names)
                    needs_refresh = refresh_scoped_tools
            except TypeError:
                assigned_names = []
                needs_refresh = True
                refresh_scoped_tools = True
            add_folder_tool = (
                profile_id == "machine"
                and "create_directory" in scoped_names
                and "create_directory" not in assigned_names
            )
            disallowed_builtin_tools = profile_id in {"machine", "self_update"} and bool(
                set(assigned_names) - set(scoped_names)
            )
            needs_refresh = needs_refresh or add_folder_tool or disallowed_builtin_tools
            if not needs_refresh:
                continue
            next_names = set(assigned_names) & enabled_names
            if refresh_scoped_tools:
                next_names |= set(scoped_names)
            if add_folder_tool:
                next_names.add("create_directory")
            if profile_id in {"machine", "self_update"}:
                next_names &= set(scoped_names)
            next_names = sorted(next_names)
            if next_names != assigned_names:
                conn.execute(
                    "UPDATE Agent_Profile SET Tool_Names = ?, Updated_At = CURRENT_TIMESTAMP WHERE ID = ?",
                    (json.dumps(next_names), profile_id),
                )

        google_profile_config = next(
            profile for profile in built_in_profiles if profile[0] == "google_cloud"
        )
        google_profile = conn.execute(
            """
            SELECT Tool_Names, Pinned_Tools, Is_User_Modified, Prompt_Version
            FROM Agent_Profile
            WHERE ID = ? AND Is_Built_In = 1
            """,
            ("google_cloud",),
        ).fetchone()
        if google_profile and int(google_profile["Prompt_Version"] or 1) < 4:
            if not google_profile["Is_User_Modified"]:
                try:
                    google_tool_names = json.loads(google_profile["Tool_Names"])
                except (TypeError, json.JSONDecodeError):
                    google_tool_names = []
                if not isinstance(google_tool_names, list):
                    google_tool_names = []
                available_google_tools = set(_google_service_tool_names())
                google_tool_names = sorted(
                    set(google_tool_names)
                    | (
                        {"manage_tasklists", "refresh_google_workspace_token"}
                        & available_google_tools
                    )
                )
                google_pinned_names = [
                    name
                    for name in google_profile_config[5]
                    if name in available_google_tools
                ]
                conn.execute(
                    """
                    UPDATE Agent_Profile
                    SET Tool_Names = ?, Pinned_Tools = ?, System_Prompt = ?,
                        Prompt_Version = 4,
                        Updated_At = CURRENT_TIMESTAMP
                    WHERE ID = ?
                    """,
                    (
                        json.dumps(google_tool_names),
                        json.dumps(google_pinned_names),
                        DEFAULT_GOOGLE_CLOUD_SYSTEM_PROMPT,
                        "google_cloud",
                    ),
                )
            else:
                conn.execute(
                    """
                    UPDATE Agent_Profile
                    SET Prompt_Version = 4, Updated_At = CURRENT_TIMESTAMP
                    WHERE ID = ?
                    """,
                    ("google_cloud",),
                )
        # Registry refresh and prompt migration can happen in either order.
        if google_profile and not google_profile["Is_User_Modified"]:
            row = conn.execute("SELECT Tool_Names, Pinned_Tools FROM Agent_Profile WHERE ID = 'google_cloud'").fetchone()
            tool_names = json.loads(row["Tool_Names"])
            pinned = json.loads(row["Pinned_Tools"] or "[]")
            batch_names = [
                name for name in ("find_drive_folders", "drive_find", "drive_download")
                if name in enabled_names
            ]
            tool_names = list(dict.fromkeys([*tool_names, *batch_names]))
            replaced = {
                "find_drive_folders": "list_drive_folders_by_name",
                "drive_find": "search_drive_files",
                "drive_download": "download_export_drive_file",
            }
            pinned = [name for name in pinned if name not in {replaced[batch] for batch in batch_names}]
            pinned = list(dict.fromkeys([*batch_names, *pinned]))
            if tool_names != json.loads(row["Tool_Names"]) or pinned != json.loads(row["Pinned_Tools"] or "[]"):
                conn.execute(
                    "UPDATE Agent_Profile SET Tool_Names = ?, Pinned_Tools = ? WHERE ID = 'google_cloud'",
                    (json.dumps(tool_names), json.dumps(pinned)),
                )
        # Upgrade built-in defaults without overwriting user-edited prompts.
        for profile_id, prompt in [
            ("assistant", DEFAULT_AGENT_SYSTEM_PROMPT),
            *((entry[0], entry[3]) for entry in built_in_profiles),
        ]:
            conn.execute(
                """UPDATE Agent_Profile SET System_Prompt = ?, Prompt_Version = 6
                   WHERE ID = ? AND Is_Built_In = 1
                     AND COALESCE(Is_User_Modified, 0) = 0 AND COALESCE(Prompt_Version, 1) < 6""",
                (prompt, profile_id),
            )

        conn.commit()


def list_agent_profiles() -> List[Dict[str, Any]]:
    ensure_agent_profile_schema()
    with get_db_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM Agent_Profile ORDER BY Is_Built_In DESC, Name COLLATE NOCASE"
        ).fetchall()
    return [_serialize_profile(dict(row)) for row in rows]


def get_agent_profile(profile_id: str) -> Optional[Dict[str, Any]]:
    ensure_agent_profile_schema()
    if profile_id == "coder":
        profile_id = "machine"
    with get_db_connection() as conn:
        row = conn.execute(
            "SELECT * FROM Agent_Profile WHERE ID = ?",
            (profile_id,),
        ).fetchone()
    return _serialize_profile(dict(row)) if row else None


def save_agent_profile(profile: Dict[str, Any], profile_id: Optional[str] = None) -> Dict[str, Any]:
    ensure_agent_profile_schema()
    if profile_id == "coder":
        profile_id = "machine"
    if profile_id == "assistant" and profile["tool_names"]:
        raise ValueError("Arya is a tool-less coordinator and delegates through specialist profiles and has no direct operational tools.")
    agent_id = profile_id or uuid.uuid4().hex
    pinned_tools = profile.get("pinned_tools") or []
    with get_db_connection() as conn:
        if profile_id:
            cursor = conn.execute(
                """
                UPDATE Agent_Profile
                SET Name = ?, Description = ?, System_Prompt = ?, Tool_Names = ?,
                    Pinned_Tools = ?, Is_User_Modified = 1,
                    Profile_Photo = ?, Updated_At = CURRENT_TIMESTAMP
                WHERE ID = ?
                """,
                (
                    profile["name"],
                    profile["description"],
                    profile["system_prompt"],
                    json.dumps(profile["tool_names"]),
                    json.dumps(pinned_tools),
                    profile.get("profile_photo"),
                    agent_id,
                ),
            )
            if cursor.rowcount == 0:
                raise KeyError(agent_id)
        else:
            conn.execute(
                """
                INSERT INTO Agent_Profile
                    (ID, Name, Description, System_Prompt, Tool_Names, Pinned_Tools, Profile_Photo, Is_User_Modified)
                VALUES (?, ?, ?, ?, ?, ?, ?, 1)
                """,
                (
                    agent_id,
                    profile["name"],
                    profile["description"],
                    profile["system_prompt"],
                    json.dumps(profile["tool_names"]),
                    json.dumps(pinned_tools),
                    profile.get("profile_photo"),
                ),
            )
        conn.commit()
    result = get_agent_profile(agent_id)
    if result is None:
        raise RuntimeError(f"Saved agent profile {agent_id!r} could not be loaded.")
    return result


def delete_agent_profile(profile_id: str) -> bool:
    ensure_agent_profile_schema()
    with get_db_connection() as conn:
        row = conn.execute(
            "SELECT Is_Built_In FROM Agent_Profile WHERE ID = ?",
            (profile_id,),
        ).fetchone()
        if row is None:
            return False
        if row["Is_Built_In"]:
            raise ValueError("Built-in agent profiles cannot be deleted.")
        conn.execute("DELETE FROM Agent_Profile WHERE ID = ?", (profile_id,))
        conn.commit()
    return True


def set_tool_agent_assignments(tool_name: str, agent_ids: List[str]) -> List[Dict[str, Any]]:
    """Assign one registered tool to the selected agent profiles."""
    ensure_agent_profile_schema()
    if "assistant" in agent_ids:
        raise ValueError("Arya is a tool-less coordinator and delegates through specialist profiles; assign operational tools to a specialist profile.")
    registry_tools = load_registry(force=True).get("tools", {})
    valid_tool_names = {
        name
        for name, info in registry_tools.items()
        if isinstance(info, dict)
        and info.get("status") == "valid"
    }
    if tool_name not in valid_tool_names:
        raise KeyError(tool_name)
    if "machine" in agent_ids and tool_name not in _machine_tool_names():
        raise ValueError("Machine may only be assigned host-operation tools.")
    if "self_update" in agent_ids and tool_name not in _self_update_tool_names():
        raise ValueError("Self Update may only be assigned repository-scoped tools.")

    with get_db_connection() as conn:
        rows = conn.execute(
            "SELECT ID, Tool_Names FROM Agent_Profile ORDER BY Name COLLATE NOCASE"
        ).fetchall()
        known_ids = {row["ID"] for row in rows}
        unknown_ids = set(agent_ids) - known_ids
        if unknown_ids:
            raise KeyError(", ".join(sorted(unknown_ids)))

        selected_ids = set(agent_ids)
        for row in rows:
            try:
                tool_names = json.loads(row["Tool_Names"])
            except (TypeError, json.JSONDecodeError):
                tool_names = []
            if not isinstance(tool_names, list):
                tool_names = []

            if row["ID"] in selected_ids:
                if "*" not in tool_names and tool_name not in tool_names:
                    tool_names.append(tool_name)
            elif "*" in tool_names:
                tool_names = sorted(valid_tool_names - {tool_name})
            else:
                tool_names = [name for name in tool_names if name != tool_name]

            conn.execute(
                """
                UPDATE Agent_Profile
                SET Tool_Names = ?, Updated_At = CURRENT_TIMESTAMP
                WHERE ID = ?
                """,
                (json.dumps(tool_names), row["ID"]),
            )
        conn.commit()
    return list_agent_profiles()


def remove_tool_from_agent_profiles(tool_name: str) -> None:
    """Remove a deleted tool from explicit profile assignments."""
    ensure_agent_profile_schema()
    with get_db_connection() as conn:
        rows = conn.execute("SELECT ID, Tool_Names FROM Agent_Profile").fetchall()
        for row in rows:
            try:
                tool_names = json.loads(row["Tool_Names"])
            except (TypeError, json.JSONDecodeError):
                continue
            if not isinstance(tool_names, list) or "*" in tool_names or tool_name not in tool_names:
                continue
            conn.execute(
                """
                UPDATE Agent_Profile
                SET Tool_Names = ?, Updated_At = CURRENT_TIMESTAMP
                WHERE ID = ?
                """,
                (json.dumps([name for name in tool_names if name != tool_name]), row["ID"]),
            )
        conn.commit()


def _serialize_profile(row: Dict[str, Any]) -> Dict[str, Any]:
    try:
        tool_names = json.loads(row["Tool_Names"])
    except (TypeError, json.JSONDecodeError):
        tool_names = []
    try:
        pinned_tools = json.loads(row.get("Pinned_Tools") or "[]")
    except (TypeError, json.JSONDecodeError):
        pinned_tools = []
    return {
        "id": row["ID"],
        "name": row["Name"],
        "description": row["Description"],
        "system_prompt": row["System_Prompt"],
        "tool_names": tool_names,
        "pinned_tools": pinned_tools,
        "prompt_version": row.get("Prompt_Version", 1),
        "is_user_modified": bool(row.get("Is_User_Modified", 0)),
        "profile_photo": row["Profile_Photo"],
        "is_built_in": bool(row["Is_Built_In"]),
        "created_at": row["Created_At"],
        "updated_at": row["Updated_At"],
    }
