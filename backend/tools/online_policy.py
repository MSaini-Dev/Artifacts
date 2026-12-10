"""Tool surface for the hosted instance. Host files and process execution stay local."""

WORKSPACE_TOOLS = frozenset({
    "search_drive_files", "find_drive_folders", "upload_create_drive_file",
    "search_emails", "read_email", "send_email",
    "create_tasklist", "manage_tasklists", "list_tasks", "add_task", "update_complete_task",
    "create_read_spreadsheet", "read_sheet_values", "write_sheet_values", "batch_read_sheet_values",
})
