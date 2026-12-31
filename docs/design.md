# How hands is made, and why

A model writes text. `hands` lets it work: it gives the model tools, runs what it asks for, shows it the result, and goes
on until the work is done. For any model with an address on this machine: one that runs here, on one of your other
machines, or at a friend's who lends it.

## What the research says (read 27 December 2026)

| Finding | Source | What we do |
|---|---|---|
| Bash alone scores as well as large tool sets or better, and costs less, for models that are good with a shell | arXiv 2609.11999, 2612.02442, 2609.20804 | `kit: .Shell` is a choice |
| For a 30B model four or more ready tools gave 15 and 10 points more; 66 % of its bash-only runs on one test ended because it called tools that were not there | arXiv 2609.20804 | `kit: .Four` (read, write, edit, bash) is the default. A call by a well-known other name is understood |
| Not overflowing the window is most of what context handling gives: 36 points at 32k, 3 at 128k | arXiv 2609.20804 | Ask the server for the window. Drop old results first, by rule, and only then have the model sum up |
| Making dropped text recoverable is not worth it | arXiv 2609.20804 | We don't |
| A fixed limit of 30 s on commands cost one harness dearly; the model should say how long | arXiv 2612.02442 | The model may give `seconds`; else 2 minutes; never over the job's own limit |
| Small models stop and say "done" with nothing made: 85 of 127 empty runs ended normally | arXiv 2611.21407 | The job may name a command that checks the work. Until it passes, "done" is not done |
| Safety belongs in the place where commands run, not in the prompt | arXiv 2612.02442 | A fence around every tool, and no fence, no tools |

Left out on purpose: plans and to-do lists, helpers of its own (subagents), MCP, skills, memory, a server, a database,
telemetry. None is needed for the loop, and each can be added outside it.

## Shape

    hands.blood   what is shared: Word, Call, Answer, Trouble, Event, Job, and two services
    model.blood   Model over HTTP: ask with a stream, try again, find the window
    fence.blood   Fence: runs one program in a sandbox, with limits
    tools.blood   the four tools, all through Fence
    place.blood   what the model is shown of the project before it asks
    room.blood    keeps the conversation inside the window
    work.blood    the loop

These are in `lib`. In `cli` is the program: a task on standard input, one JSON line for each event on standard output.

Everything a tool does goes through `Fence`, reading and writing files too. So a link in the project that points outside
leads nowhere, and there is one place to get right. The command that checks the work runs in it too.

**The fence.** Reads: the system's own programs and libraries, tool folders, the project. Writes: the project and a
folder of its own for this job. Folders with programs of your own only when named with `--tools`, and
more that may be written only when named with `--also`. No network at all. No environment of ours. On macOS `sandbox-exec`, on Linux `bwrap`,
elsewhere it refuses. `around` says that the whole program already runs in a sandbox, as under x0x-symphony; only the
caller can say so, never a file in the project. When a command ends, is stopped or takes too long, everything it started
is ended too.

In `.git`, the parts that can make git run a command later (`hooks`, `config`, `config.worktree`, `commondir`, `info`,
`modules`, `worktrees`) cannot be written, and `.git` itself cannot be moved. Otherwise a project could plant something
that runs outside the fence when you next use git. A project folder that is a home folder, holds one, or holds sign-ins is
refused. Paths reach the profile as parameters, never as text in it.

On macOS no `.git` further down in the project can be made or changed either. On Linux those further down are not
guarded, so be careful with `git` in a folder below that a model has made.

**What it cannot stop on macOS.** The kernel lets every program read the arguments and the environment of your other
programs (`KERN_PROCARGS2`), and no sandbox rule changes that. Tried on macOS 27.3: rules on `sysctl-read`, on
`process-info` and on system calls. Only Apple's own programs are spared. The fence has no network, but what a command
prints goes to the model, and the model may be a friend's. So the server's key comes from a file and never from the
environment, and secrets are best kept out of the environment altogether. This holds for every sandbox made with
`sandbox-exec`.

**The model.** Only `http://127.0.0.1:PORT`. Never follows to another place.

| What happens | What `hands` does |
|---|---|
| 503, 429, 502, 504 or no connection | tries again after 1, 2, 4, 8, 15, 30 s; then gives up |
| The conversation is too long, says the server | makes room, asks once more; a second time ends the job |
| Nothing arrives for 5 minutes | gives up; before the first word 10 minutes, because a model may be loading |
| A call with arguments that are no JSON | the model hears so; nothing runs |
| An answer cut off at its limit in the middle of a call | nothing of it runs; the model hears to do it in smaller parts |
| An unknown tool | `shell`, `read_file`, `str_replace` and such are understood; otherwise the model hears what there is |
| `<tool_call>{…}</tool_call>` in the text and no real call | taken as a call |
| The same call with the same result 3 times | the model hears so; at 6 the job ends as stuck |
| Nothing said and nothing done | one nudge, then it ends |
| Status 500, or an answer that breaks off | asks again, three times for a 500 and once for the other: often the server could not read the call that the model wrote |
| A thought in the text, as `<think>…</think>` | taken as a thought, not as an answer |

**Few words.** Nearly all the time goes into what the model writes, and its thoughts are written too. A request costs
little beside that, and reading costs little: one local model wrote 90 tokens in the time in which it read 2,600.

- It thinks well once (`--think once`, which is what it does by itself). Until it has read something and thought for
  more than 600 bytes about it, or calls write or edit, nothing is said about how much to think. From then on it is
  asked to think little, sent as `reasoning_effort`. A model that has to think little from the start overlooks what
  stands in half a sentence, and one that may think freely at every step thinks again about what it has settled. Many
  models can only think or not think. With those this is the same as `--think full`, except that endless thoughts are
  broken off.
- A server that refuses the question with 400 or 422 is asked again without that word, once for a job. Ollama does so
  when a model cannot think at all.
- Asked to think little, a model still turns in circles now and then, once for 6,000 tokens where 200 would do. After
  24,000 bytes of thought without a word or a call it is broken off, gets the end of its own thoughts back, and is
  told to act on what is most likely. After its one good thought that comes at 9,000, and with `--think low` at 3,000,
  and each time it gets three times as much, up to 27,000. After five times with no call in between it is stuck. With
  `--think none` or `full` there is no such end.
- It is shown the project before it asks: the names, and the files as calls and results as if it had read them. All of
  them while together they have at most 16 KB and take at most an eighth of the window; of more only those that the
  task names, and of large ones the first lines. They are read inside the fence, and make room later like any other
  result. What is hidden or sounds like a secret is not shown by itself, because the model may be somebody else's. Nor
  is it in the list of names, and the model is told when a name was left out because it sounds like a secret, so that
  it does not take such a file for missing. `may` is asked for each file, not for the names.
- The rules and the tools are the same for every job, so a server that keeps what it has read reads them once.
- Calls are kept without what goes without saying (`from: 1`, `seconds: 120`), and the model does not hear the full path
  of the project. It takes what it reads as a pattern, and would write both again in every call.
- `edit` asks for as short a piece as will do.

**Quick and still right.** A model that thinks little says that it is done when it is not. This stands against that.

- The one good thought, at the place where it counts.
- `--check`. It is told to the model at the start. After an answer that only changed files it is run at once, unless it is
  slow, and the model hears the result with that of its changes. It never ends the job by itself: a check seldom covers all
  that a task asks for, and only the model has read the task.
- With `--think low` or `none`, and without a check, the model is asked once, when it says that it is done, to go through
  the task sentence by sentence and to hold against it the files that have changed or that the task names, which it is
  shown as they are now. If it is sure, its first words stay the last. Not when the task speaks of a test and the project
  has one, and not when it has called no tool. As a rule at the start the same words did nothing: a model looks for what
  is missing when it is asked for just that, and when it has the files before it instead of its memory.
- `--think full`, for hard work that nothing tests.

Tried and left out: a sentence with the last command that ends the job when it goes well. It saved one short request at
most, was seldom used, and needed many rules so that a hidden failure did not count as done.

Also tried and left out, because the model was not right more often: letting it think well a second time, when it first
sees the result of its own trial; and the last look above with `--think once` too, which doubled the time.

**Measured** against [pi](https://github.com/earendil-works/pi), a very small harness too, with one model
(Qwen4-35B-A3B, 8 bit, about 90 tokens a second), the same server and, but for some of the harder ones, the two taking turns:

| Small coding tasks, the hidden tests decide | | right | seconds for one round of all |
|---|---|---|---|
| Six that nobody saw while `hands` was made, six rounds | hands | 36 of 36 | 58 |
| | pi | 36 of 36 | 89 |
| Eight harder ones, used while it was made | hands | 32 of 43 | 195 |
| | pi | 40 of 47 | 309 |

So it is about one and a half times as fast. On hard work that nothing tests, pi's way, thinking freely at every step, is
right more often. `--check` and `--think full` are made for that, and were not measured here. Nearly all the time goes
into what the model writes, and nothing that was tried makes that much less without the work getting worse. This is one
model; others may differ.

**Room.** The server is asked how much the model holds, and once more after the first answer, because Ollama only knows
then. Without a word from it 32,768 tokens are taken for granted. Older thoughts go first, then the text of older
results, by rule; only then does the model sum up. A result is never removed, only its text, because servers refuse a
call without its result. What is asked and what may be written together stay under the window.

**The caller decides.** `may: (Call) -> Verdict` with `.Yes` or `.No(why)`. There is no "ask first" value, so nothing can
mistake it for yes; whoever wants to ask a person does so inside `may`. It is asked after other names are translated and the arguments are read, so an odd name for the shell
does not get past a rule about the shell. `on: (Event) -> bool` stops it, also in the middle of an answer or a command.

**Limits.** On macOS all that one command starts may only bring the processes of the whole machine to a little above
what they were, and on Linux a quarter of what the owner may have stays free, so that a program that goes on copying
itself leaves room for others. Time, requests and tokens, for the whole job. At one it ends as `.Spent`. When the
server does not say how many tokens it used, they are estimated, rather too high than too low.
