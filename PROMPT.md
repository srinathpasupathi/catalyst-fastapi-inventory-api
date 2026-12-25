# Setup prompt

Open this folder in Claude Code, Codex or Cursor on a machine with the Catalyst CLI, and paste this:

```text
Set up this inventory API in my own Catalyst by Zoho project. Read README.md and AGENTS.md first.

1. Check that the Catalyst CLI is installed and that I am logged in. If not, tell me what to run.
2. Show me my Catalyst projects and ask which one to use. Do not pick one yourself.
3. Run catalyst init for that project. Keep the existing catalyst.json.
4. Create the StockItem and StockMovement tables exactly as in README.md. If you cannot create tables, give me the steps for the console and wait. Check with me that sku in StockItem, and seq_key and request_id in StockMovement, are unique columns.
5. Copy inventory_api/app-config.example.json to inventory_api/app-config.json. Put a new random value of 64 hex characters in API_KEYS. Do not print it and do not commit the file.
6. Make a Python 3.13 virtual environment, install requirements-dev.txt and run python -m pytest. Stop if a test fails.
7. Tell me what will be deployed and where, and ask me before you run: catalyst deploy --only appsail:inventory-api
8. After the deploy, call /health, then /items without a key (it must answer 401). Then ask me before you create a test item and movement.
9. Tell me the URL and which file holds the API key. Do not repeat the key.
```
