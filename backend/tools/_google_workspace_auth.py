"""Start the one-time, user-consented Google Workspace OAuth flow."""

from backend.tools.google_workspace import _reauthorize_google_workspace


def main() -> None:
    print(_reauthorize_google_workspace())


if __name__ == "__main__":
    main()
