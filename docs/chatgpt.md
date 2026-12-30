# ChatGPT

ChatGPT on the web connects to MCP servers over the internet, and a normal MailBridge setup only listens on your own computer. To use the two together, you need the [web access setup](web-access.md), which adds a sign-in page with MFA.

That setup is new and hasn't been tried with the real ChatGPT yet. OpenAI also limits which plans can add a custom MCP server. To see if yours can, open [Plugins](https://chatgpt.com/plugins), select the plus button and look for **Add custom MCP server**.

Please don't open the local port, turn off the token or paste a mailbox password into ChatGPT to make it work.

[OpenAI's connection requirements](https://help.openai.com/en/articles/12584461-connecting-custom-mcp-servers-in-chatgpt)
