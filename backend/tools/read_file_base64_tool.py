import base64

def read_file_base64(file_path: str) -> str:
    """Read a file from the local filesystem and return its contents encoded as a base64 string."""
    with open(file_path, 'rb') as f:
        data = f.read()
    return base64.b64encode(data).decode('utf-8')
