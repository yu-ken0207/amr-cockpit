# The robot as MCP tools

A program that speaks the [Model Context Protocol](https://modelcontextprotocol.io) can use the robot through the cockpit: one tool for each thing [the assistant](assistant.md) can do with it. The tools come from the running cockpit, so they are those of the robot it is connected to.

```bash
pip install 'amr-cockpit[mcp]'
claude mcp add robot -- python -m amr_cockpit.mcp_server          # Claude Code, for example
```

It runs on the machine of the client, over stdio, and asks the cockpit at `--cockpit` (default `http://127.0.0.1:8960`). That machine must be among `[agent] allow_networks`, which is this machine only unless set.

- `about` tells what the robot is, where it is, and the places, routes and shelves it knows. `stop` stops it where it stands. The rest are the assistant's actions: `goto`, `look`, `measure`, `approach`...
- Each call is one step and returns once the step is over, with the result, the reason of a failure and what to do about it. A client that gives a call up stops the robot.
- **The client starts the robot by itself**: there is no **Start** to press. Let your client ask you before each tool that moves it, unless you mean it to go alone. Tools that only read are marked so.
- **A person comes first**, as for [any agent](patrol.md#agent-api): refused while somebody drives, a mode runs or the emergency stop is on; taking the controls ends the step. Keep-out zones, the safety stop and the go-home battery hold, and small moves keep within 2 m of where the last long drive ended.
- **Photos stay in the cockpit** unless the server is started with `--photos`, as the client may send them to a model in the cloud. The answers of the local vision model, as text, do go to the client. With it, people in the photos are masked first.
- Saving a place takes an admin, as on the page: whoever the client reaches the cockpit as ([Accounts](accounts.md)).
- Standing orders are a person's to make, so there are no tools for them.

Without MCP, `GET /api/agent/actions` lists the same actions with their arguments, and `POST /api/agent/step` with `{"step": {"do": "move", "meters": 0.5}, "by": "my agent"}` does one.
