# Hermes Agent

An earlier Yahoo-only version of this server has been used with Hermes. These steps are for Hermes and [MailBridge with Docker](docker.md) on the same computer.

1. Pick a Hermes profile and check what it already has: `hermes -p NAME mcp list`.
2. Add the server with your own port: `hermes -p NAME mcp add mailbridge --url http://127.0.0.1:18121/mcp`. When it asks for a bearer token, paste the contents of `client-token` at the hidden prompt.
3. Check it with `hermes -p NAME mcp test mailbridge`, then start a new conversation so the tools load.

The test lists the tools. It doesn't sign in to your mailbox. If this assistant can also run commands on your computer, remember that it can reach the profile files directly.

[Hermes documentation](https://hermes-agent.nousresearch.com/docs/)
