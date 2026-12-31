# hands

Gives a language model hands: it reads, writes and runs commands in one folder until the job is done. A small agent
harness for models that run on your own machines, written in [Blood](https://github.com/anomalyco/blood). It is a program
and a library, made for [MootStone](https://github.com/saorsa-labs/mootstone) and of use without it.

```bash
scripts/build.sh
echo "Make the tests pass." | build/hands --at http://127.0.0.1:8080 --project ~/code/heron --check "make test"
```

The address is that of any server that speaks as OpenAI's does (`/v1/chat/completions`), such as llama.cpp, Ollama,
LM Studio, vLLM or oMLX. It has to be on this computer. A model elsewhere needs a tunnel or something like x0x-lend.

- **Four tools, or one.** read, write, edit and bash; or with `--kit shell` bash alone, which is enough for strong models.
- **It works inside a fence.** What it runs can write in that folder and in one of its own that is removed at the end. It
  has no network and none of your environment, and of the rest of your files it reads only the system's programs and those
  of Homebrew, and the folders that you name with `--tools`. It can also write in those that you name with `--also`, for
  a tool that keeps something in one place for all its runs. Without a fence it runs nothing. The fence is `sandbox-exec`
  on macOS and `bwrap` on Linux.
- **In that folder it needs no yes from you**, so give it one that git can bring back. The model reads what is in it, and
  so does whoever runs the model.
- **`--check` names a command that succeeds when the work is right.** Until it does, "done" is not done.
- **It wastes little time.** Nearly all of it goes into what the model writes, so it thinks well once, when it has read
  the task and the files, and little after that (`--think none|low|once|full`). It is shown the project's files at the
  start, when they are small or the task names them. Never by itself what is hidden or sounds like a secret.
- **It looks back** with `--think low` or `none`. Without a check or tests, a model that says it is done is shown once what
  it has changed, and is asked to hold it against the task.
- **It copes with small models**: tools by other names, calls written into the text, broken arguments, thoughts in the
  wrong place, a server that is busy or still loading, and windows from 2,000 tokens up.
- **It ends**: after an hour or 150 requests, unless you say otherwise with `--minutes`, `--asks` and `--tokens`. Ctrl-C
  ends it at once, and everything it started.
- **What happens** is written as one JSON object on each line, for another program to follow. `--keep FILE` keeps the
  conversation, so that the next job goes on from it. That file holds what the model read.

`build/hands --help` shows the rest. [How it is made, and why](docs/design.md) has the research behind it.

## What to know

- On macOS every program, fenced in or not, can read the environment of most of your other programs. No sandbox rule
  stops that. So keep tokens out of it, above all when the model is not yours. The key for the server comes from a file,
  with `--key`.
- Linux is written but not tried yet. Windows has no fence, so there `hands` refuses.
- Young, and not yet reviewed by anyone outside.

## In your own program

```
Dep { name: "hands", source: .Git { url: "https://github.com/saorsa-labs/hands.git", rev: "COMMIT", path: "lib" }, caps: [.Clock, .Env, .Fs, .Net, .Process, .Random, .Scheduler] }
```

`hands.work.work(job, may, on)` does a job. `may` is asked before each call and answers `.Yes` or `.No(why)`. `on` hears
what happens, and stops it by returning false. The model and the fence are services, `hands.Model.Http` and
`hands.Fence.Os`, so tests can put others in their place. [cli/main.blood](cli/main.blood) shows all of it.

## Working on it

```bash
blood check && blood test && scripts/build.sh && scripts/try-hands.py
```

`scripts/try-hands.py` runs the real program against made-up servers, also with models that want to get out.

## License

MIT OR Apache-2.0, as you like.
