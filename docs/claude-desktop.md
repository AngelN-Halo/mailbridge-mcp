# Claude Desktop

This hasn't been tested inside Claude Desktop yet. The local connection has been tested on Linux with the MCP Python SDK.

1. Follow Option A in the [README](../README.md) on the computer that runs Claude Desktop.
2. Open the developer settings and edit the local MCP configuration.
3. Add the `mailbridge` entry the setup printed under `mcpServers`. Keep any entries that are already there.
4. Restart the app and ask it to use only `get_capabilities`.

Never put your mailbox password in that file or in a chat. The remote connector screen is a different feature, and it can't reach a server on your computer.
