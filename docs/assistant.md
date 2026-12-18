# One-sentence commands

Say what the robot should do in one sentence, typed or spoken: *"Go to the meeting room, take a photo, then come back."* A language model on your own network turns it into steps the cockpit already knows, the page shows them, and nothing moves until somebody presses **Start**.

![The Command panel with a plan](images/assistant.png)

## What it can do

A plan is made of at most 12 of these steps:

| Step | What the robot does |
|---|---|
| Go to a place | drives to a saved place (leaving the dock first if it is on it) |
| Go back to the dock | drives home |
| Take a photo | saves a photo, as the **Photo** button does |
| Say something | says a sentence through its speaker |
| Wait | waits up to 10 minutes |
| Run a route | runs a saved patrol route to the end |

The model sees only the names of the saved places and routes and a line on what the robot is doing now. It cannot drive by hand, change settings or do anything else. When the sentence asks for something these steps cannot do, or is a question, it answers in words and makes no plan.

## Turning it on

Any server that speaks the OpenAI chat API works. With [Ollama](https://ollama.com) on a machine on the same network:

```toml
[assistant]
url = "http://192.168.1.20:11434/v1"   # the model server; the cockpit adds /chat/completions
model = "gemma4:12b"
extra = { reasoning_effort = "none" }  # sent with every request: here, no thinking, for an answer in a few seconds
```

Without `[assistant]` the **Command** button is not shown. `api_key = "..."` is sent as a bearer token for servers that want one. The model has to be able to answer in JSON (`response_format` `json_object`); a model of 8 B parameters or more makes reliable plans, and one that thinks before answering is better told not to, or it takes far longer.

## Speaking instead of typing

The **Speak** button records up to 15 seconds and turns it into text on the cockpit's own machine with [faster-whisper](https://github.com/SYSTRAN/faster-whisper); nothing is sent elsewhere. It needs the extra package:

```bash
pipx install "amr-cockpit[voice]"     # or: pip install "amr-cockpit[voice]"
```

The first spoken command downloads the model into the data folder (`whisper/`), about 1.5 GB for the default `medium`, and takes a while; later ones take a few seconds. On a GPU it is faster, on a CPU it still works.

```toml
[assistant]
voice = true              # false hides the Speak button
whisper_model = "medium"  # "small" is a third of the size and fine for English, but often wrong for Chinese and Japanese
```

Browsers allow the microphone only on https:// pages and on the computer's own address (`localhost`). On a phone at `http://192.168.x.x` the button stays grey; open the cockpit through the tunnel ([From outside](remote.md)) to speak from it.

## Checking the model

A model may put another place in for one it was not given: asked for a meeting room the robot has not saved, one sent it to a shelf's home. Before trusting a new model, and after saving new places, let it plan sentences made from the robot's own places and routes:

```bash
amr-cockpit --config cockpit.toml --check-commands --lang zh-TW
```

Each saved place gets "go there, take a photo and come back", each route "run it once", and there are "go home", a place the robot does not have and a question. Each line says what the model planned, **OK** when those are the steps it should have, **WRONG** with the steps it should have had otherwise. It only plans: nothing is driven, and it can run while the cockpit does. It exits with 1 when something came out wrong, so it can run in a script.

Sentences of your own go in a text file, one a line (`#` starts a comment), given after the option: `--check-commands mine.txt`. They are shown with what was planned, not judged. `--lang` is `en` (the default), `zh-TW` or `ja`.

## While it runs

- Starting a plan takes control of the robot, as driving does; while somebody else has control, **Start** is refused until they let go.
- The panel shows each step as it is done, and the top bar says **Following a command**.
- **Stop** in the panel ends it, and anybody who can open the cockpit may press it, viewers too. The emergency stop, **Cancel**, and driving by hand all stop it as well.
- A step that fails ends the plan, and the panel says why (could not reach the place, stuck on the way, the camera did not answer...).
- While a plan runs, going home after the robot sat idle waits for it, as it does for a patrol. At the battery threshold the plan ends and the robot goes home.

Operators and admins can make and start plans; viewers only see them and can stop them ([Accounts and roles](accounts.md)).
