import re


def desktop_workflow_agent(request: str) -> str | None:
    """Identify explicit Desktop operations whose scope is clear from the request."""
    text = request.casefold()
    if not re.search(r"\bdesktop\b", text):
        return None
    local_action = re.search(r"\b(move|organize|organise|rename|create|sort|verify)\b", text)
    already_local = re.search(
        r"\b(already downloaded|have been downloaded|downloaded files|desktop root|without downloading|avoid downloading)\b",
        text,
    )
    if local_action and already_local:
        return "machine"
    if (re.search(r"\b(?:google\s+drive|from\s+drive)\b", text)
            and re.search(r"\bdownload\b", text) and re.search(r"\bfolder\b", text)):
        return "google_cloud"
    if local_action and re.search(r"\b(?:folder|directory|move|rename|organize|organise|sort)\b", text) and not re.search(r"\b(?:google\s+drive|from\s+drive)\b", text):
        return "machine"
    return None


def explicit_desktop_folder(request: str) -> str | None:
    matches = list(re.finditer(
        r"(?:rename.{0,60}?\bto|(?:desktop|local)\s+folder\s+(?:named|called))\s+[`\x22]([^`\x22]+)[`\x22]",
        request, flags=re.IGNORECASE,
    ))
    return matches[-1].group(1) if matches else None

def explicit_my_drive_path(request: str) -> list[str] | None:
    """Read an explicit My Drive > parent > folder path from a request."""
    match = re.search(r"\bmy drive\s*>\s*([^\r\n.!?;`]+)", request, flags=re.IGNORECASE)
    if not match:
        return None
    parts = [part.strip(' \t"') for part in match.group(1).split(">")]
    return parts if parts and all(parts) else None


def desktop_call_error(scope, name, args, request):
    from pathlib import Path
    from backend.runtime.desktop import desktop_alias, desktop_directory

    if not scope:
        return None
    expected = explicit_desktop_folder(request)
    if scope == "google_cloud" and name == "drive_download":
        requested_path = explicit_my_drive_path(request)
        if requested_path:
            if args.get("folder_path") != requested_path or args.get("folder_name") or args.get("file_ids"):
                return f"Use folder_path={requested_path!r} exactly, starting below My Drive."
            expected = expected or requested_path[-1]
        elif not (args.get("folder_name") or args.get("folder_path")) or args.get("file_ids"):
            return "Use folder_name or folder_path to download the complete Drive folder tree."
        source = re.search(r"\bfolder\s+(?:named\s+|called\s+)?[`\x22]([^`\x22]+)[`\x22]", request, flags=re.IGNORECASE)
        if source and not requested_path and args.get("folder_name") != source.group(1):
            return "Use the exact Drive source folder named in the request."
        paths = [args.get("destination_dir")]
    elif scope == "machine":
        paths = ([args.get("source"), args.get("destination")] if name == "machine_move_path"
                 else [args.get("path")])
    else:
        return None

    try:
        root = desktop_directory()
        resolved = [
            desktop_alias(value) or Path(value).resolve() for value in paths if isinstance(value, str) and value
        ]
        if len(resolved) != len(paths) or any(not path.is_relative_to(root) for path in resolved):
            return "Use a path under the actual Desktop."
        if scope == "google_cloud":
            destination = resolved[0]
            if destination.parent != root or (expected and destination.name.casefold() != expected.casefold()):
                return "Use Desktop/<requested final folder> as the download destination."
        if scope == "machine" and name == "machine_move_path" and root in resolved:
            return "Move the requested files, not the entire Desktop."
        if scope == "machine" and name == "machine_move_path" and expected:
            if not resolved[-1].is_relative_to(root / expected):
                return "Move the files into the requested Desktop folder."
    except (OSError, ValueError) as exc:
        return str(exc)
    return None


def verified_desktop_result(scope, messages, request):
    from pathlib import Path
    import json
    from langchain_core.messages import ToolMessage
    from backend.runtime.desktop import desktop_directory

    try:
        root = desktop_directory()
    except OSError:
        return None
    expected = explicit_desktop_folder(request)
    destination = root / expected if expected else None
    moves = []
    verified_listing = None
    for message in messages:
        if not isinstance(message, ToolMessage):
            continue
        try:
            envelope = json.loads(message.content)
            if envelope.get("status_code") != 200:
                continue
            data = envelope.get("data") or {}
        except (ValueError, TypeError, AttributeError):
            continue
        if not isinstance(data, dict):
            continue
        if scope == "google_cloud" and message.name == "drive_download":
            folder = Path(data.get("destination") or ".")
            if (data.get("verified_files") is not None and folder.parent == root
                    and (destination is None or folder == destination) and folder.is_dir()):
                return envelope
        if scope == "machine":
            if message.name == "machine_move_path" and data.get("destination"):
                moved = Path(data["destination"])
                if moved.is_relative_to(root) and (destination is None or moved.is_relative_to(destination)):
                    moves.append(moved)
                    verified_listing = None
            if message.name in {"machine_list_dir", "machine_file_info"} and data.get("path"):
                folder = Path(data["path"])
                if folder != root and folder.is_relative_to(root) and (destination is None or folder == destination):
                    verified_listing = (folder, envelope)
    if verified_listing:
        folder, envelope = verified_listing
        needs_move = bool(re.search(r"\b(move|organize|organise|sort|rename)\b", request.lower()))
        if folder.is_dir() and (not needs_move or (moves and all(path.is_relative_to(folder) and path.exists() for path in moves))):
            summary = f"Verified {len(set(moves))} moved path(s) in {folder}." if moves else f"Verified Desktop folder: {folder}."
            return {"message": summary, "data": {"destination": str(folder)}}
    return None
