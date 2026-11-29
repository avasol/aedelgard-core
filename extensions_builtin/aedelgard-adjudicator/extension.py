"""aedelgard-adjudicator — security adjudication provider (code extension).

This extension provides the Jev adjudicator provider. It declares the typesafe
keyring slot. No tools, no routes, no MCP server.
"""
# The extension module for a code extension must exist and be valid Python.
# It can be minimal since this extension contributes no tools, routes, or MCP.
# The actual provider is implemented in harness.adjudicator_jev.


def register(ctx):
    """The package only declares the typesafe keyring slot."""
    return None