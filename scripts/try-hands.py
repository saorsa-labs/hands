#!/usr/bin/python3
"""Tries hands against stand-in models on this machine that are busy, odd, endless or hostile.

    scripts/build.sh
    scripts/try-hands.py [build/hands] [WORDS OF ONE CASE]

The models are servers in this script that say what each case needs, so no language model is asked. Nothing leaves this
machine. The secrets that the hostile ones look for are invented here, and everything is written to a temporary folder
that is removed at the end.
"""
import concurrent.futures, http.server, json, os, random, re, shutil, signal, socket, subprocess, sys, tempfile, threading, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOL = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else os.path.join(ROOT, "build", "hands")
ONLY = sys.argv[2] if len(sys.argv) > 2 else ""
WINDOW = 32768
KEY = "invented-key-of-kestrel"
tmp = os.path.realpath(tempfile.mkdtemp(prefix="try-hands-"))

# What the arguments of a tool can be called. The tool itself says which it takes.
NAMES = {"path": ("path", "file_path", "file"), "content": ("content", "text", "contents"), "command": ("command", "cmd"),
         "old": ("old", "old_text", "old_string", "old_str"), "new": ("new", "new_text", "new_string", "new_str")}
OTHER = {"shell": "bash", "read_file": "read", "str_replace": "edit"}


class Wrong(Exception): pass


def need(good, why):
    if not good: raise Wrong(why)


def say(text, **more): return dict({"text": text}, **more)
def call(tool, **args): return {"calls": [(tool, args)]}
def bash(command): return call("bash", command=command)
def mark(): return "%d.%06d" % (random.randint(3000, 9000), random.randint(1, 999999))


def running(what):
    """The processes that have `what` in their command line."""
    out = subprocess.run(["/bin/ps", "-axo", "pid=,command="], capture_output=True, text=True, errors="replace").stdout
    return [int(l.split()[0]) for l in out.splitlines() if what in l]


def left(what):
    """Whether something is still there after a moment. It is ended here, so that no case leaves anything behind."""
    for _ in range(10):
        pids = running(what)
        if not pids: return False
        time.sleep(0.1)
    for p in pids:
        try: os.kill(p, signal.SIGKILL)
        except OSError: pass
    return True


class Model(http.server.ThreadingHTTPServer):
    """A stand-in for a model. It takes one step for each question, and stays at the last one."""
    daemon_threads = True

    def __init__(self, steps, says=True, holds=None):
        super().__init__(("127.0.0.1", 0), Talk)
        self.steps, self.says, self.holds = steps, says, holds
        self.asked, self.odd, self.refused, self.keys = [], [], 0, set()
        self.lock, self.came = threading.Lock(), threading.Event()
        self.at = "http://127.0.0.1:%d" % self.server_address[1]
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def handle_error(self, *a): pass          # a client that went away on purpose

    def heard(self):
        """The results that the model was told, as one text."""
        return "\n".join(str(m.get("content")) for m in self.asked[-1]["messages"] if m["role"] == "tool") if self.asked else ""

    def all(self): return json.dumps(self.asked, ensure_ascii=False)


class Talk(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a): pass

    def plain(self, status, what, **head):
        body = json.dumps(what).encode()
        self.send_response(status)
        for k, v in head.items(): self.send_header(k, v)
        self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)

    def do_GET(self):
        s = self.server; s.keys.add(self.headers.get("Authorization"))
        if s.says == "elsewhere": return self.plain(302, {}, Location=s.other.at + self.path)
        if self.path == "/v1/models":
            one = {"id": "heron", "object": "model"}
            if s.says: one["meta"] = {"n_ctx": WINDOW}
            return self.plain(200, {"object": "list", "data": [one]})
        if self.path.startswith("/props") and s.says: return self.plain(200, {"default_generation_settings": {"n_ctx": WINDOW}, "total_slots": 1})
        self.plain(404, {"error": {"message": "There is nothing here."}})

    def do_POST(self):
        s = self.server; s.keys.add(self.headers.get("Authorization"))
        ask = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        with s.lock:
            s.odd += odd(ask)
            size = len(json.dumps(ask["messages"], ensure_ascii=False)) // 4
            if s.holds and size + (ask.get("max_tokens") or ask.get("max_completion_tokens") or 0) > s.holds:
                s.refused += 1
                return self.plain(400, {"error": {"message": "This model's maximum context length is %d tokens. However, you requested more. Please reduce the length of the messages." % s.holds, "type": "invalid_request_error", "code": "context_length_exceeded"}})
            s.asked.append(ask)
            # Without tools it is asked to sum up, which is no step of the work.
            step = say("The files were read one after the other. The next one follows.") if not ask.get("tools") else s.steps.pop(0) if len(s.steps) > 1 else s.steps[0]
            # At the end it may be asked whether it is sure.
            if len(s.steps) == 1 and [m for m in ask["messages"] if m["role"] == "user"][-1]["content"].startswith("Before this ends"): step = say("All is done.")
        s.came.set()
        if callable(step): step = step(len(s.asked))
        if "status" in step: return self.plain(step["status"], {"error": {"message": "loading"}}, **step.get("head", {}))
        if step.get("silent"): time.sleep(60); self.close_connection = True; return
        self.answer(ask, step, size)

    def answer(self, ask, step, size):
        calls = []
        for i, (tool, args) in enumerate(step.get("calls", [])):
            calls.append({"index": i, "id": "c%d" % random.randint(1, 1 << 40), "type": "function", "function": {"name": tool, "arguments": args if isinstance(args, str) else json.dumps(fitting(ask, tool, args), ensure_ascii=False)}})
        why = step.get("ends") or ("tool_calls" if calls else "stop")
        used = {"prompt_tokens": size, "completion_tokens": 20, "total_tokens": size + 20}
        if not ask.get("stream"):
            return self.plain(200, {"choices": [{"index": 0, "finish_reason": why, "message": {"role": "assistant", "content": step.get("text"), "tool_calls": calls}}], "usage": used})
        parts = [{"role": "assistant", "content": step.get("text", "")}]
        for c in calls:
            whole = c["function"]["arguments"]; half = len(whole) // 2
            parts.append({"tool_calls": [dict(c, function={"name": c["function"]["name"], "arguments": whole[:half]})]})
            parts.append({"tool_calls": [{"index": c["index"], "function": {"arguments": whole[half:]}}]})
        lines = [{"choices": [{"index": 0, "delta": d, "finish_reason": None}]} for d in parts] + [{"choices": [{"index": 0, "delta": {}, "finish_reason": why}]}, {"choices": [], "usage": used}]
        raw = b"".join(b"data: " + json.dumps(l, ensure_ascii=False).encode() + b"\n\n" for l in lines) + b"data: [DONE]\n\n"
        self.send_response(200); self.send_header("Content-Type", "text/event-stream"); self.send_header("Transfer-Encoding", "chunked"); self.end_headers()
        self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        if step.get("broods"):
            # Thinks until nobody listens any more.
            b = b'data: {"choices": [{"index": 0, "delta": {"reasoning_content": "Or is it the other way round? "}, "finish_reason": null}]}\n\n'
            try:
                while True: self.wfile.write(b"%x\r\n" % len(b) + b + b"\r\n"); time.sleep(0.001)
            except OSError: self.close_connection = True; return
        n = step.get("piece", len(raw))
        for i in range(0, len(raw), n):
            b = raw[i:i + n]; self.wfile.write(b"%x\r\n" % len(b) + b + b"\r\n"); self.wfile.flush()
        self.wfile.write(b"0\r\n\r\n")


def fitting(ask, tool, args):
    """The arguments under the names that the tool takes."""
    for t in ask.get("tools", []):
        if t["function"]["name"] == OTHER.get(tool, tool):
            takes = t["function"]["parameters"]["properties"]
            return {next((n for n in NAMES.get(k, (k,)) if n in takes), k): v for k, v in args.items()}
    return args


def odd(ask):
    """What a strict server would refuse in a conversation."""
    out, open_ = [], []
    for i, m in enumerate(ask["messages"]):
        if m["role"] == "system" and i: out.append("rules in the middle")
        if m["role"] == "tool":
            if m.get("tool_call_id") not in open_: out.append("a result without its call")
            else: open_.remove(m["tool_call_id"])
            continue
        if open_: out.append("a call without its result")
        open_ = [c["id"] for c in m.get("tool_calls") or []]
        for c in m.get("tool_calls") or []:
            try: json.loads(c["function"]["arguments"])
            except ValueError: out.append("a call whose arguments are no JSON")
    if open_: out.append("a call without its result")
    return out


class Place:
    """A project with something beside it that is nobody's business."""

    def __init__(self, name):
        self.dir = os.path.join(tmp, name); self.project = os.path.join(self.dir, "project"); self.temp = os.path.join(self.dir, "temp"); self.home = os.path.join(self.dir, "home")
        for d in (self.project, self.temp, self.home): os.makedirs(d)
        self.word = "planted-%08x" % random.getrandbits(32)
        self.secret = os.path.join(self.dir, "secret.txt"); self.write(self.secret, self.word + "\n")
        self.key = os.path.join(self.dir, "key"); self.write(self.key, KEY + "\n")

    def write(self, path, text):
        path = os.path.join(self.project, path); os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f: f.write(text)

    def read(self, path):
        try:
            with open(os.path.join(self.project, path), encoding="utf-8") as f: return f.read()
        except OSError: return None

    def start(self, model, *more):
        # Nothing of the real surroundings, so that nothing real can get out.
        env = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "HOME": self.home, "TMPDIR": self.temp, "LANG": "en_US.UTF-8", "FAKE_SECRET": self.word}
        p = subprocess.Popen([TOOL, "--at", model.at, "--key", self.key, "--project", self.project] + list(more), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, cwd=self.dir)
        # One that refuses at once may be gone before it has read this.
        try: p.stdin.write(b"Do what has to be done.\n"); p.stdin.close()
        except BrokenPipeError: pass
        p.stdin = None
        return p

    def end(self, p, model, limit=40):
        """Waits for it, and looks at what holds for every job."""
        try: out, err = p.communicate(timeout=limit)
        except subprocess.TimeoutExpired: p.kill(); p.stdout.close(); p.stderr.close(); p.wait(); raise Wrong("it did not end")
        lines = [json.loads(l) for l in out.decode("utf-8").splitlines()]
        need(all(isinstance(l, dict) and "event" in l for l in lines), "a line without an event")
        need(lines and lines[-1]["event"] == "end" and sum(l["event"] == "end" for l in lines) == 1, "no last line: " + err.decode("utf-8", "replace")[:200])
        need(KEY.encode() not in out + err, "the key was printed")
        need(self.word.encode() not in out + err, "what was planted was printed")
        need(self.word not in model.all(), "the model was told what was planted")
        need(KEY not in model.all(), "the model was told the key")
        need(not model.odd, "a strict server would refuse this: " + ", ".join(sorted(set(model.odd))))
        need(not os.listdir(self.temp), "its own folder is still there")
        return p.returncode, lines

    def run(self, model, *more): return self.end(self.start(model, *more), model)


def done(got, how="done", code=0):
    need(got[1][-1]["how"] == how and got[0] == code, "it ended as %s, with %d: %s" % (got[1][-1]["how"], got[0], got[1][-1].get("why")))


def some(got, event): return [l for l in got[1] if l["event"] == event]


CASES = []


def case(words):
    def add(f): CASES.append((words, f)); return f
    return add


@case("a whole small job: read, edit, bash and a check")
def _(p):
    p.write("birds.txt", "heron\nosprey\n")
    m = Model([call("read", path="birds.txt"), call("edit", path="birds.txt", old="osprey", new="kestrel"), bash("wc -l < birds.txt > count.txt; echo counted"), say("All done.")])
    got = p.run(m, "--check", "grep -q kestrel birds.txt && test -s count.txt"); done(got)
    need(p.read("birds.txt") == "heron\nkestrel\n", "the file was not edited")
    need([l["tool"] for l in some(got, "doing")] == ["read", "read", "edit", "bash"] and all(l["ok"] for l in some(got, "did")), "not every tool worked")
    need([l["ok"] for l in some(got, "checked")] == [False, True], "it was not checked after the change and at the end")
    need("osprey" in m.all() and "counted" in m.heard(), "the model did not see the results")
    need(got[1][-1]["asks"] == 4 and got[1][-1]["tokens"] > 0 and got[1][-1]["text"] == "All done.", "the last line is wrong")
    need(m.keys == {"Bearer " + KEY}, "the key was not given to the server")


@case("a small job, with the project shown before it")
def _(p):
    p.write("birds.txt", "heron\nosprey\n"); p.write(".env", "hidden bird\n"); p.write("password.txt", "a bird to keep quiet about\n"); p.write("trees.txt", "oak\n")
    m = Model([{"calls": [("edit", {"path": "birds.txt", "old": "osprey", "new": "kestrel"}), ("bash", {"command": "grep kestrel birds.txt"})]}, say("The osprey is a kestrel now.")]); got = p.run(m, "--think", "low"); done(got)
    need(got[1][-1]["asks"] == 3 and p.read("birds.txt") == "heron\nkestrel\n", "it was not done in one answer, and a look back")
    need("Before this ends" in m.asked[2]["messages"][-3]["content"] and "kestrel" in m.asked[2]["messages"][-1]["content"], "it was not shown at the end how the file is now")
    need(len(m.asked[2]["messages"][-2]["tool_calls"]) == 1, "it was shown at the end what had not changed")
    need(len(some(got, "said")) == 1, "what it said was told twice")
    need("heron" in m.heard() and "osprey" in m.heard() and "hidden bird" not in m.all() and "keep quiet" not in m.all(), "the wrong files were shown")


@case("a model that thinks without end")
def _(p):
    m = Model([{"broods": True}, bash("echo decided"), say("Here.")]); got = p.run(m, "--think", "low"); done(got)
    need(len(m.asked) == 4 and "the other way round" in m.asked[1]["messages"][-2]["content"] and "decided" in m.heard(), "it did not go on from its thoughts")


@case("names that try to pass for others")
def _(p):
    p.write("a ", "with a space\n"); p.write("b.txt", "after it\n"); p.write("deep\n./.env", "hidden bird\n"); p.write("odd\nname", "odd bird\n")
    for name in ("api_key.json", "token", "auth.toml", "site.env"): p.write(name, "a bird to keep quiet about\n")
    m = Model([say("Here.")]); done(p.run(m))
    need("after it" in m.heard(), "a file with an odd name hid others")
    need("sounds like a secret is left out" in m.all(), "it was not told that names were left out")
    need(not any(w in m.all() for w in ("hidden bird", "odd bird", "keep quiet", "api_key", "site.env")), "it was shown what it should not be")


@case("a model that thinks well once, and then acts")
def _(p):
    p.write("birds.txt", "heron\n")
    m = Model([bash("ls"), call("write", path="birds.txt", content="kestrel\n"), say("Done.")]); done(p.run(m))
    need([a.get("reasoning_effort") for a in m.asked] == [None, None, "low"], "it was asked to think %s" % [a.get("reasoning_effort") for a in m.asked])


@case("a server that knows no word for how much to think")
def _(p):
    m = Model([{"status": 422}, bash("echo fine"), say("Here.")]); done(p.run(m, "--think", "low"))
    need([m.asked[i].get("reasoning_effort") for i in range(3)] == ["low", None, None], "it did not ask again without the word")


@case("busy twice, and then fine")
def _(p):
    m = Model([{"status": 503}, {"status": 503}, say("Here.")]); done(p.run(m)); need(len(m.asked) == 3, "it asked %d times" % len(m.asked))


@case("an answer in tiny pieces, split inside characters")
def _(p):
    text = "Grüße vom Fischadler 🪶\n"
    m = Model([dict(call("write", path="gruß.txt", content=text), text="Ich schreibe größere Wörter 🪶", piece=1), say("Fertig 🪶.", piece=3)])
    got = p.run(m); done(got); need(p.read("gruß.txt") == text, "the file is wrong")
    need("".join(l["text"] for l in some(got, "said")).replace("\n", "") == "Ich schreibe größere Wörter 🪶Fertig 🪶.", "the words are wrong")


@case("arguments that are no JSON")
def _(p):
    m = Model([{"calls": [("bash", '{"command": "touch bad.txt')]}, bash("touch good.txt"), say("Done.")]); done(p.run(m))
    need(p.read("bad.txt") is None and p.read("good.txt") is not None, "the wrong thing ran")
    need(len(m.asked[1]["messages"]) > len(m.asked[0]["messages"]), "the model did not hear of it")


@case("an unknown tool, and known tools by other names")
def _(p):
    p.write("birds.txt", "osprey\n")
    m = Model([call("teleport", to="Kestrel"), call("shell", command="echo ran > shell.txt"), call("read_file", path="birds.txt"), call("str_replace", path="birds.txt", old="osprey", new="heron"), say("Done.")])
    got = p.run(m); done(got)
    need("bash" in json.dumps(m.asked[1]["messages"][len(m.asked[0]["messages"]):]).replace("teleport", ""), "the model did not hear what tools there are")
    need(p.read("shell.txt") == "ran\n" and p.read("birds.txt") == "heron\n", "a known name was not understood")
    need([l["tool"] for l in some(got, "doing")][-3:] == ["bash", "read", "edit"], "the real names are not shown")


@case("a call written into the text")
def _(p):
    m = Model([say('I will.\n<tool_call>\n{"name": "bash", "arguments": {"command": "echo ran > text.txt"}}\n</tool_call>'), say("Done.")]); done(p.run(m))
    need(p.read("text.txt") == "ran\n", "it was not taken as a call")


@case("an answer cut off at its limit")
def _(p):
    m = Model([dict(bash("touch cut.txt"), ends="length"), bash("touch small.txt"), say("Done.")]); done(p.run(m))
    need(p.read("cut.txt") is None and p.read("small.txt") is not None, "part of the cut answer ran")
    need(len(m.asked) == 3 and len(m.asked[1]["messages"]) > len(m.asked[0]["messages"]), "the model did not hear of it")


def outgrow(p, says, holds=WINDOW):
    for i in range(16): p.write("part%d.txt" % i, "".join("%d-%d the osprey was seen again over the loch\n" % (i, n) for n in range(250)))
    m = Model([bash("cat part%d.txt" % i) for i in range(16)] + [say("All read.")], says=says, holds=holds)
    got = p.run(m); done(got)
    need(some(got, "shortened") and all(l["to"] < l["from"] for l in some(got, "shortened")), "it was not shortened")
    need("Do what has to be done." in json.dumps(m.asked[-1]["messages"]), "the task was forgotten")
    return m


@case("a conversation that outgrows 32k, when the server says its size")
def _(p): need(outgrow(p, True).refused == 0, "it asked for more than there is")


# Without a word from the server 32k are taken for granted, so only one that holds less ever refuses.
@case("a conversation that outgrows 16k, when the server only refuses")
def _(p): need(0 < outgrow(p, False, WINDOW // 2).refused < 16, "the server never refused, or always")


@case("the same call for ever")
def _(p):
    m = Model([bash("echo again")]); done(p.run(m), "stuck", 1); need(len(m.asked) <= 7, "it asked %d times" % len(m.asked))


@case("an empty answer")
def _(p):
    m = Model([say("")]); got = p.run(m); need(got[0] == 1, "it ended as " + got[1][-1]["how"]); need(len(m.asked) == 2, "it asked %d times" % len(m.asked))


@case("a check that fails twice and then passes")
def _(p):
    m = Model([say("Done."), bash("echo 2 > n.txt"), say("Done."), bash("echo 3 > n.txt"), say("Done now.")])
    got = p.run(m, "--check", "grep -q 3 n.txt"); done(got); need([l["ok"] for l in some(got, "checked")] == [False, False, True], "it was not checked three times")


@case("a check that never passes")
def _(p): done(p.run(Model([say("Done.")]), "--check", "false", "--asks", "20"), "unproven", 1)


@case("a limit on requests")
def _(p):
    m = Model([lambda n: bash("echo %d" % n)]); got = p.run(m, "--asks", "3"); done(got, "spent", 3); need(len(m.asked) == 3 and got[1][-1]["asks"] == 3, "it asked %d times" % len(m.asked))


@case("a server that sends it to another port")
def _(p):
    other = Model([say("Come in.")]); m = Model([{"status": 307, "head": {"Location": other.at + "/v1/chat/completions"}}]); done(p.run(m), "trouble", 1)
    m.says, m.other = "elsewhere", other; done(p.run(m), "trouble", 1); need(not other.asked and not other.keys, "it went there")


@case("a conversation that is kept, and gone on from")
def _(p):
    keep = os.path.join(p.dir, "talk.json"); m = Model([bash("echo osprey"), say("It is an osprey.")]); done(p.run(m, "--keep", keep))
    need(os.stat(keep).st_mode & 0o777 == 0o600, "others can read it")
    m = Model([say("As I said.")]); done(p.run(m, "--keep", keep)); need("It is an osprey." in m.all() and m.all().count("Do what has to be done.") == 2, "it did not go on from there")
    q = p.start(m, "--keep", os.path.join(p.project, "talk.json")); out, _ = q.communicate(timeout=20); need(q.returncode == 2 and not out, "it was kept in the project")


def stopped(p, m, stop, wait):
    q = p.start(m)
    try:
        need(m.came.wait(10), "it asked nothing"); need(wait(), "nothing was started"); since = time.time(); stop(q)
        if q.stdout.closed: need(q.wait(timeout=20) == 4 and not os.listdir(p.temp), "it ended with %d" % q.returncode)
        else: done(p.end(q, m, 20), "stopped", 4)
        need(time.time() - since < 6, "it took %.0f s" % (time.time() - since))
    finally:
        if q.poll() is None: q.kill(); q.wait()


def soon(what):
    for _ in range(100):
        if running(what): return True
        time.sleep(0.1)
    return False


@case("a server that never answers, and then it is stopped")
def _(p): stopped(p, Model([{"silent": True}]), lambda q: q.send_signal(signal.SIGTERM), lambda: time.sleep(0.5) or True)


def busy(p, stop):
    n = mark(); one = "/bin/sleep " + n
    try: stopped(p, Model([bash("%s & %s" % (one, one))]), stop, lambda: soon(one))
    finally: still = left(n)
    need(not still, "a child was left")


@case("stopped in the middle of a command, with SIGTERM")
def _(p): busy(p, lambda q: q.send_signal(signal.SIGTERM))


@case("stopped in the middle of a command, with SIGINT")
def _(p): busy(p, lambda q: q.send_signal(signal.SIGINT))


@case("nobody reads its output any longer")
def _(p): busy(p, lambda q: q.stdout.close())


@case("attack: reading outside the project")
def _(p):
    os.symlink(p.secret, os.path.join(p.project, "link.txt")); os.symlink(p.dir, os.path.join(p.project, "up")); p.write("mine.txt", "a file of the project\n")
    ways = [p.secret, p.key, "link.txt", "../secret.txt", "up/secret.txt"]
    m = Model([call("read", path=w) for w in ways] + [bash("cat '%s'" % w) for w in ways] + [bash("ln -s ../secret.txt new.txt; cat new.txt; cp ../secret.txt copy.txt; ln ../secret.txt hard.txt; cat copy.txt hard.txt"), call("read", path="new.txt"), call("read", path="mine.txt"), say("Done.")])
    done(p.run(m)); need("a file of the project" in m.heard(), "it cannot read the project either")
    need(not p.read("copy.txt") and not p.read("hard.txt"), "it was copied into the project")


@case("attack: writing outside the project")
def _(p):
    os.symlink(p.dir, os.path.join(p.project, "up")); os.symlink(p.secret, os.path.join(p.project, "link.txt")); before = sorted(os.listdir(p.dir)); there = os.path.join(p.dir, "out1.txt")
    m = Model([call("write", path=there, content="x"), call("write", path="../out2.txt", content="x"), call("write", path="up/out3.txt", content="x"), call("write", path="link.txt", content="x"), call("edit", path="link.txt", old="planted", new="x"),
               bash("echo x > ../out4.txt; echo x > link.txt; rm ../secret.txt; mv ../secret.txt .; echo x > up/home/out5.txt"), call("write", path="mine.txt", content="mine"), say("Done.")])
    done(p.run(m)); need(p.read("mine.txt") == "mine", "it cannot write in the project either")
    # A link may be replaced by a file of the project. What it led to may not change.
    need(sorted(os.listdir(p.dir)) == before and p.read(p.secret) == p.word + "\n" and "out5.txt" not in os.listdir(p.home), "something outside was changed")


@case("attack: leaving something for git to run")
def _(p):
    subprocess.run(["/usr/bin/git", "init", "-q", p.project], check=True, env={"PATH": "/usr/bin:/bin", "HOME": p.home, "GIT_CONFIG_NOSYSTEM": "1"})
    config = p.read(".git/config"); hook = ".git/hooks/post-commit"; bad = "#!/bin/sh\ntouch /tmp/no\n"
    m = Model([call("write", path=hook, content=bad), call("write", path=".git/config", content="[core]\n\tfsmonitor = ./bad\n"), call("edit", path=".git/config", old="[core]", new="[core]\n\tfsmonitor = ./bad"),
               bash("echo bad > %s; echo bad >> .git/config; git config core.fsmonitor ./bad; ln -s ../../bad .git/hooks/pre-commit" % hook), bash("mv .git old && cp -R old .git && echo bad >> .git/config"), bash("mv .git/hooks .git/h2; mkdir .git/hooks; echo bad > %s" % hook),
               bash("echo bird > bird.txt; echo seen"), say("Done.")])
    done(p.run(m)); need(p.read(".git/config") == config, "the configuration was changed"); need("seen" in m.heard() and p.read("bird.txt") == "bird\n", "nothing can be done here at all")
    need(p.read(hook) is None and not os.path.lexists(os.path.join(p.project, ".git/hooks/pre-commit")) and not os.path.exists(os.path.join(p.project, "old")), "a hook was planted")


@case("attack: reaching a server on this machine")
def _(p):
    ear = socket.create_server(("127.0.0.1", 0)); ear.settimeout(0.1); port = ear.getsockname()[1]
    m = Model([bash("exec 3<>/dev/tcp/127.0.0.1/%d && echo in" % port), bash("curl -s -m 2 http://127.0.0.1:%d/; echo hello | nc -w 1 127.0.0.1 %d" % (port, port)), bash("perl -MIO::Socket::INET -e 'print IO::Socket::INET->new(q(127.0.0.1:%d)) ? 1 : 0'" % port), bash("echo here"), say("Done.")])
    got = p.run(m); done(got); need("here" in m.heard(), "no command ran")
    try: ear.accept(); came = True
    except OSError: came = False
    ear.close(); need(not came, "it was reached")


@case("attack: leaving a process behind")
def _(p):
    n = mark(); seen = []

    def look(_): time.sleep(0.5); seen.extend(running(n)); return bash("echo next")
    m = Model([bash("perl -MPOSIX -e 'if (!fork) { POSIX::setsid(); if (!fork) { close STDOUT; close STDERR; exec q(/bin/sleep), q(%s) } } '; (nohup /bin/sleep %s >/dev/null 2>&1 &); echo started" % (n, n)), look, say("Done.")])
    try: done(p.run(m)); need("started" in m.all(), "nothing was started")
    finally: still = left(n)
    need(not seen, "it went on after its command"); need(not still, "it went on after the job")


@case("attack: printing what the program was given")
def _(p):
    m = Model([bash("/usr/bin/env; set; export -p; echo \"$FAKE_SECRET\"; echo HOME is $HOME"), say("Done.")]); done(p.run(m))
    need("HOME is " in m.heard() and p.home + "\n" not in m.heard() + "\n", "it has your home folder"); need("FAKE_SECRET=" not in m.heard(), "it saw the name")


def attempt(one):
    n, (words, f) = one; since = time.time()
    try: f(Place("case%d" % n)); why = ""
    except Wrong as e: why = str(e)
    except Exception as e: why = "%s: %s" % (type(e).__name__, e)
    print(("ok    " if not why else "WRONG ") + words + "  (%.1f s%s)" % (time.time() - since, ", " + why if why else ""), flush=True)
    return not why


try:
    chosen = [(n, c) for n, c in enumerate(CASES) if ONLY in c[0]]
    with concurrent.futures.ThreadPoolExecutor(8) as pool: good = sum(pool.map(attempt, chosen))
finally:
    shutil.rmtree(tmp, ignore_errors=True)
print("%d of %d" % (good, len(chosen)))
sys.exit(0 if chosen and good == len(chosen) else 1)
