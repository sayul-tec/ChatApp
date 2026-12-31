"""Retired developer account provisioning helper.

The previous script created an account with a default password and a fixed
2FA code. That insecure path has been removed. Use the normal registration
flow and configure a strong password plus TOTP/email 2FA instead.
"""
import sys


def main() -> int:
    print(
        "create_dev_testing.py is retired: fixed developer credentials and "
        "2FA bypasses have been removed. Register a normal account instead.",
        file=sys.stderr,
    )
    return 2


if __name__ == "__main__":
    sys.exit(main())
