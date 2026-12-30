# Cursor

This is an example and hasn't been tested inside Cursor yet.

Set up [MailBridge with Docker](docker.md). Put the contents of your `client-token` file in a private environment variable named `MAILBRIDGE_TOKEN` that Cursor can see. Then add this to your personal `~/.cursor/mcp.json`, with your own port:

```json
{
  "mcpServers": {
    "mailbridge": {
      "url": "http://127.0.0.1:18121/mcp",
      "headers": {"Authorization": "Bearer ${env:MAILBRIDGE_TOKEN}"}
    }
  }
}
```

Restart Cursor and look over the tool list before you use it. A personal configuration makes your mail available in every project you open. Cloud agents can't reach an address on your computer. If the variable doesn't work, don't paste the token into the file instead.
