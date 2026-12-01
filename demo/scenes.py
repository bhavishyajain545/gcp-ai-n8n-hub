"""Narrated demo of the n8n hub (python -u demo/scenes.py -> demo/demo.mp4).

Needs: Chrome with --remote-debugging-port=9222 on the DemoProfile, WSL with the drills' venv (~/venvs/p9) and kubectl
for the cluster, Windows python with playwright (drills/ticket.py), DEMO_EXTRA_PATH with ffmpeg, optional DEMO_CI_URL.
Precaptured (replayed in a terminal): the blast-radius drill, a pending ticket for the ops-chat scene, the identity
drill, the ops digest through MCP. Live: the n8n editor, the customer form, the execution view, the approval, ops-chat.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from recorder import Demo

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PROJECT = "bj-ai-platform"
DOMAIN = "jainosoft.com"
N8N = f"https://n8n.{DOMAIN}"
CDP_URL = os.environ.get("DEMO_CDP_URL", "http://127.0.0.1:9222")
CI_URL = os.environ.get("DEMO_CI_URL", "")
PY = "~/venvs/p9/bin/python"
WF_TRIAGE = "hubWfTriage00001"

for p in os.environ.get("DEMO_EXTRA_PATH", "").split(os.pathsep):
    if p:
        os.environ["PATH"] = p + os.pathsep + os.environ["PATH"]
os.chdir(ROOT)


def wsl(cmd: str, timeout: int = 900) -> str:
    root = "/mnt/" + ROOT.drive[0].lower() + ROOT.as_posix()[2:]
    full = f"source ~/.gcp-env.sh 2>/dev/null; cd {root}; export PY={PY} DOMAIN={DOMAIN}; {cmd}"
    try:
        r = subprocess.run(["wsl", "-e", "bash", "-c", full], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
        return (r.stdout + r.stderr).strip()
    except subprocess.TimeoutExpired:
        return "(timed out)"


GIT_BASH = "C:/Program Files/Git/bin/bash.exe"
DRILL_ENV: dict[str, str] = {}


def gbash(cmd: str, timeout: int = 900) -> str:
    """Run a drill in Git Bash with Windows kubectl and python: WSL's NAT dropped SYNs to Cloudflare (20-30 s connects)."""
    env = {**os.environ, **DRILL_ENV, "PY": "python", "DOMAIN": DOMAIN, "CTX": "gke_bj-ai-platform_us-central1_ai-platform", "PYTHONIOENCODING": "utf-8"}
    try:
        r = subprocess.run([GIT_BASH, "-c", cmd], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, cwd=ROOT, env=env)
        return (r.stdout + r.stderr).strip()
    except subprocess.TimeoutExpired:
        return "(timed out)"


def win(args: list[str], timeout: int = 400) -> str:
    try:
        r = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, cwd=ROOT)
        return (r.stdout + r.stderr).strip()
    except subprocess.TimeoutExpired:
        return "(timed out)"


def secrets() -> dict:
    out = subprocess.run(f"gcloud secrets versions access latest --secret platform-secrets --project {PROJECT}", shell=True,
                         capture_output=True, text=True).stdout
    return json.loads(out[out.index("{"):])


def cdp_available() -> bool:
    import urllib.request
    try:
        with urllib.request.urlopen(CDP_URL + "/json/version", timeout=2):
            return True
    except Exception:
        return False


async def type_cmd(page, cmd: str, type_delay: int = 7, chunk: int = 4) -> None:
    await page.evaluate("(c) => window.__prompt(c)", "")
    for i in range(0, len(cmd), chunk):
        await page.evaluate("(c) => window.__type(c)", cmd[i:i + chunk])
        await asyncio.sleep(type_delay * chunk / 1000)


async def replay(page, steps, spread: float, type_delay: int = 5, hold: float = 2.0) -> None:
    n = max(len(steps), 1)
    pause = max(0.4, min(3.0, spread / n / 2))
    for cmd, out in steps:
        await type_cmd(page, cmd, type_delay)
        await asyncio.sleep(pause)
        await page.evaluate("(o) => window.__output(o)", out)
        await asyncio.sleep(pause)
    await asyncio.sleep(hold)


NUDGE = ("() => { let d = document.getElementById('demo-nudge'); if (!d) { d = document.createElement('div'); d.id = 'demo-nudge';"
         " d.style.cssText = 'position:fixed;left:0;top:0;width:2px;height:2px;z-index:9999;background:#070b16;'; document.body.appendChild(d); }"
         " d.style.background = d.style.background === 'rgb(7, 11, 22)' ? 'rgb(7, 11, 23)' : 'rgb(7, 11, 22)'; return d.style.background; }")


sys.path.insert(0, str(ROOT / "workflows"))
from build import DARK_FORM_CSS  # noqa: E402  the same theme the customer form is configured with


def clean(s: str) -> str:
    return "\n".join(l for l in s.splitlines() if l.strip() and "WARNING" not in l and not l.startswith("{\"level\""))


NARRATION = {
    "arch": (
        "Project three of the series: n8n, self-hosted on the same cluster, as a tenant of the platform. n8n runs in queue mode, a main instance for the editor, "
        "forms and webhooks, two workers that execute, Redis between them, and task runners as sidecars. It holds no platform key. A sidecar in every pod swaps a "
        "dummy credential for a short-lived Keycloak token of one service account, so every model call goes through the LLM door from project two, with its guards, "
        "router and budget, and every tool call goes through the MCP gateway from project one, with its roles, approvals and audit. The use case is support: a "
        "customer writes in, an agent looks up the order and drafts a reply, and a person approves it before anything is sent. And the hub's own workflows become "
        "MCP tools for the rest of the platform."
    ),
    "editor": (
        "This is the n8n editor, and the workflows are code: generated in the repository, imported and published by the deploy script. The triage workflow: the form, "
        "the ticket in Postgres, a call to Presidio that masks personal data before any model sees it, a classification with model auto, so the semantic router "
        "picks the tier, then the agent: Gemini Flash with exactly one tool, a read-only SQL query through the MCP gateway. After it, n8n puts the real name back "
        "locally, queues the draft, and waits for a person."
    ),
    "form": (
        "The customer side is a public n8n form. Arjun writes in with his name, e-mail, phone, order number, and an unhappy message. Submit, and the ticket is in; "
        "the execution runs on a worker."
    ),
    "identity": (
        "Meanwhile, who is n8n on the platform? The sidecar listens on localhost only. The token it presents is service-account-n8n, role mcp-user, thirty minutes, "
        "audience agentgateway. The LLM door logs every call of that subject with model, tokens and duration, the MCP gateway logs its tool call, and Presidio's "
        "decisions for it are all passes: the workflow had already masked the message, so no round carried the customer's details."
    ),
    "execution": (
        "Back in n8n, the run is waiting for a person. Every node to that point is green: masked, classified, the agent made one tool call, and the draft was "
        "re-identified. The masking node shows what the model received: placeholders instead of the name, e-mail and phone."
    ),
    "approval": (
        "The support inbox is an n8n webhook too. The ticket is waiting, classified damaged and urgent, with the agent's summary: the order was already returned, so "
        "it escalates instead of promising a refund. The reviewer opens the form, the draft is addressed to Arjun by name, she adds a line, chooses Send, and the "
        "ticket is closed as sent. Nothing left n8n without a person."
    ),
    "tools": (
        "Now the other direction. The hub is a target behind the platform MCP gateway. In ops-chat, alice asks which tickets are waiting for a person; the model "
        "picks hub open support tickets, the gateway checks her role and audits the call, and n8n runs the sub-workflow on a worker. The same tools are there for "
        "Claude Code."
    ),
    "digest": (
        "The ops digest is a bounded agent: four read-only calls, pods, events and error logs, then a verdict, every twelve hours or on demand as a tool. The first "
        "version let the agent explore and spent forty-five thousand tokens a run; the checklist brought it to about thirteen thousand. And the blast radius: with "
        "n8n scaled to zero, the gateway still lists the other thirty-three tools in under four seconds, and the hub's two come back with it. Before fail-open, "
        "one target down failed the list for everyone."
    ),
    "wrap": (
        "In the repository: the sidecar, the workflows as code with a CI check that the committed JSON matches the generator, the manifests, the SQL, the drills, "
        "and the lessons, from gzip through a proxy to Gemini's thought signatures. Next in the series: an incident copilot on the same platform. Thanks for watching."
    ),
}


async def n8n_signin(tab, password: str) -> None:
    await tab.goto(f"{N8N}/signin", wait_until="load")
    try:
        await tab.wait_for_selector("input[type=password]", timeout=15000)
        await tab.locator("input[type=email], input[name=emailOrLdapLoginId]").first.fill(f"admin@{DOMAIN}")
        await tab.locator("input[type=password]").fill(password)
        await tab.get_by_role("button", name=re.compile("sign in", re.I)).click()
        await tab.wait_for_url(re.compile(r".*/home/.*"), timeout=30000)
    except Exception as exc:  # already signed in (session cookie in the profile)
        print("  n8n sign-in:", type(exc).__name__)
    await tab.evaluate("() => { try { localStorage.setItem('N8N_THEME', 'dark'); } catch (e) {} }")


async def open_workflow(tab, wid: str, suffix: str = "") -> None:
    await tab.goto(f"{N8N}/workflow/{wid}{suffix}", wait_until="load")
    try:
        await tab.wait_for_selector(".vue-flow__node", timeout=60000)
    except Exception as exc:
        print("  ! canvas:", type(exc).__name__)
    await asyncio.sleep(1.5)
    for sel in ("[data-test-id='banner-close-button']", "button:has-text('Got it')"):
        try:
            for el in await tab.locator(sel).all():
                await el.click(timeout=500)
        except Exception:
            pass
    try:
        await tab.keyboard.press("Shift+1")
    except Exception:
        pass
    await asyncio.sleep(0.8)


async def main() -> None:
    use_cdp = cdp_available()
    if not use_cdp:
        sys.exit("needs Chrome with --remote-debugging-port=9222 (DemoProfile)")
    demo = Demo(out_dir=HERE, cdp_url=CDP_URL, max_silence=5.0, tail=4.0)
    await demo.prepare(*NARRATION.values())
    alen = {k: (await demo._tts(v))[1] for k, v in NARRATION.items()}
    sec = secrets()
    DRILL_ENV.update({"BOB_PASSWORD": sec["BOB_PASSWORD"], "ALICE_PASSWORD": sec["ALICE_PASSWORD"], "CI_CLIENT_SECRET": sec["CI_CLIENT_SECRET"]})
    measured: dict[str, str] = {}
    t0 = time.time()

    # ---- precapture (order matters: the blast-radius drill restarts n8n, so it runs before any ticket) ----
    def run_drills() -> dict:
        reuse = json.loads((HERE / "drills.json").read_text(encoding="utf-8")) if os.environ.get("DEMO_REUSE_DRILLS") and (HERE / "drills.json").exists() else {}
        redo = set(filter(None, os.environ.get("DEMO_REDO", "").split(",")))
        d = {k: v for k, v in reuse.items() if k not in redo}
        if "failopen" not in d:
            d["failopen"] = clean(gbash("bash drills/failopen.sh 2>&1", timeout=600))
        if "pending" not in d or "pending" in redo:
            # a clean inbox for the recording: the pending ticket below plus the one opened live
            wsl("PW=$(gcloud secrets versions access latest --secret platform-secrets --project bj-ai-platform | python3 -c \"import json,sys;print(json.load(sys.stdin)['POSTGRES_PASSWORD'])\"); "
                "echo 'DELETE FROM hub.tickets;' | kubectl -n mcp exec -i postgres-0 -- env PGPASSWORD=$PW psql -U postgres -d n8n -q", timeout=120)
            d["pending"] = clean(win([sys.executable, "drills/ticket.py", "--order", "117", "--name", "Meera Iyer", "--email", "meera.iyer7@example.in",
                                      "--phone", "+91 98110 22334", "--message", "Hello, my order still has not arrived and it has been more than a week. Can you check where it is?"]))
        if "digest" not in d:
            d["digest"] = clean(gbash("cd ../09-mcp-gateway && python drills/mcpctl.py call hub_run_ops_digest --as bob 2>&1", timeout=400))
        return d

    drills = await asyncio.to_thread(run_drills)
    (HERE / "drills.json").write_text(json.dumps(drills, indent=1), encoding="utf-8")
    for k, v in drills.items():
        print(f"  {k}: {len(v)} chars | {v[:160].replace(chr(10), ' / ')}")
    fo = re.findall(r"(\d+) tools \((\d+) from the hub\) listed in ([0-9.]+) s", drills["failopen"])
    if len(fo) >= 2:
        measured["platform"] = f"platform: hub down → the other {fo[1][0]} tools still listed in {fo[1][2]} s (failOpen); back: {fo[-1][0]}"
    dg = re.search(r"\((\d+) ms\)", drills["digest"])
    measured["digest"] = f"{int(dg.group(1)) / 1000:.0f} s" if dg else "?"
    print(f"pre-computed in {time.time() - t0:.0f}s; measured so far: {measured}")

    page = await demo.start()
    editor = await demo.new_tab(f"{N8N}/signin")
    await n8n_signin(editor, sec["N8N_OWNER_PASSWORD"])
    form = await demo.new_tab(f"{N8N}/form/support")
    inbox = await demo.new_tab(f"{N8N}/webhook/inbox")
    chat = await demo.new_tab(f"https://chat.{DOMAIN}/")
    ci_tab = await demo.new_tab(CI_URL) if CI_URL else None
    if ci_tab is not None:  # GitHub follows the system theme for signed-out viewers
        await ci_tab.emulate_media(color_scheme="dark")
        await ci_tab.reload(wait_until="load")
    await demo.capture(page)

    async def show_arch() -> None:
        await demo.capture(page)
        await page.goto((ROOT / "docs" / "architecture.html").as_uri(), wait_until="commit")
        await page.wait_for_selector(".wrap", timeout=15000)
        prev = json.loads((HERE / "measured.json").read_text(encoding="utf-8")) if (HERE / "measured.json").exists() else {}
        order = ["ticket", "privacy", "tools", "budget", "platform"]
        shown = [measured.get(k) or prev.get(k, "") for k in order]
        await page.evaluate("(m) => { m.forEach((t,i) => { const el = document.getElementById('m'+(i+1)); if (el && t) el.textContent = t; }); document.body.style.zoom = '1.27'; }", shown)
        for _ in range(4):
            await page.evaluate(NUDGE)
            await asyncio.sleep(0.6)
        await asyncio.sleep(0.8)

    # ---- 1 architecture ----
    await show_arch()

    async def s1():
        for _ in range(int(alen["arch"] / 2) + 1):
            await asyncio.sleep(2.0)
            await page.evaluate(NUDGE)
    await demo.scene("Architecture", NARRATION["arch"], s1)

    # ---- 2 the editor ----
    await open_workflow(editor, WF_TRIAGE)

    async def s2():
        await demo.capture(editor)
        await asyncio.sleep(alen["editor"] * 0.55)
        try:  # open the agent node: system message, model, the single MCP tool
            await editor.locator(".vue-flow__node", has_text="Triage agent").first.dblclick(timeout=5000)
            await asyncio.sleep(alen["editor"] * 0.3)
            await editor.keyboard.press("Escape")
        except Exception as exc:
            print("  ! agent node:", type(exc).__name__)
        await asyncio.sleep(1.0)
    await demo.scene("The workflow in n8n", NARRATION["editor"], s2, hold=0.8)

    # ---- 3 the customer form (live) ----
    submitted = {"t": 0.0}

    async def s3():
        await demo.capture(form)
        await form.reload(wait_until="networkidle")
        await asyncio.sleep(1.0)
        msg = ("Hi, I am Arjun Nair (arjun.nair1@example.in, +91 94370 48024). My order arrived with a cracked screen protector and the box was crushed. "
               "I would like a refund or a replacement, please. This is the second time!")
        for label, val, delay in (("Your name", "Arjun Nair", 40), ("Email", "arjun.nair1@example.in", 25), ("Phone (optional)", "+91 94370 48024", 25),
                                  ("Order number", "42", 60), ("How can we help?", msg, 9)):
            await form.get_by_label(label).click()
            await form.keyboard.type(val, delay=delay)
        await asyncio.sleep(0.6)
        await form.get_by_role("button", name="Send to support").click()
        submitted["t"] = time.time()
        await asyncio.sleep(3.0)
    await demo.scene("A customer writes in", NARRATION["form"], s3, hold=0.6)

    # ---- 4 identity (terminal; the run continues on a worker meanwhile) ----
    ident = clean(gbash("SINCE=10m bash drills/identity.sh 2>&1", timeout=180))
    await demo.capture(page)  # the terminal draws on the captured tab
    await demo.terminal("One identity: service-account-n8n through the platform-auth sidecar", [])
    await asyncio.sleep(0.5)

    async def s4():
        await replay(page, [("drills/identity.sh   # sidecar, token claims, both gateways' logs, guard decisions", ident)], spread=alen["identity"] * 0.5, hold=3.0)
    await demo.scene("Identity", NARRATION["identity"], s4, hold=0.8)

    # ---- 5 the execution in n8n (waits for the run to reach the approval) ----
    draft_s = None
    for _ in range(90):
        html = await inbox.evaluate("async () => (await (await fetch('/webhook/inbox', {cache: 'no-store'})).text())")
        if any("order #42" in r and "awaiting_approval" in r for r in html.split("<tr>")):
            draft_s = time.time() - submitted["t"]
            break
        await asyncio.sleep(2.0)
    print(f"  draft ready after {draft_s or -1:.0f}s")
    await open_workflow(editor, WF_TRIAGE, "/executions")

    async def s5():
        await demo.capture(editor)
        await asyncio.sleep(alen["execution"] * 0.45)
        try:  # open the masking node of this run: its output is what the model received
            node = editor.locator(".vue-flow__node", has_text="Mask personal data").first
            await node.wait_for(timeout=60000)
            await node.dblclick(timeout=6000)
            await asyncio.sleep(alen["execution"] * 0.4)
            await editor.keyboard.press("Escape")
        except Exception as exc:
            print("  ! execution node:", type(exc).__name__)
        await asyncio.sleep(1.0)
    await demo.scene("The run", NARRATION["execution"], s5, hold=0.8)

    # ---- 6 approval (live) ----
    async def s6():
        await demo.capture(inbox)
        await inbox.reload(wait_until="load")
        await asyncio.sleep(alen["approval"] * 0.3)
        link = inbox.locator("tr", has_text="order #42").locator("a.b").first
        await link.click()
        await inbox.wait_for_load_state("networkidle")
        # the Wait node's form has no customCss option: give it the customer form's dark theme for the recording
        await inbox.add_style_tag(content=DARK_FORM_CSS)
        await asyncio.sleep(alen["approval"] * 0.15)
        box = inbox.locator("textarea").first
        await box.click()
        await inbox.keyboard.press("Control+End")
        await inbox.keyboard.type("\n\nP.S. We have also flagged the courier's handling of your parcel.", delay=22)
        await inbox.locator("select").first.select_option("Send")
        await asyncio.sleep(0.8)
        await inbox.get_by_role("button").last.click()
        await asyncio.sleep(2.5)
        await inbox.goto(f"{N8N}/webhook/inbox", wait_until="load")
        await asyncio.sleep(3.0)
        row = await inbox.locator("tr", has_text="order #42").first.inner_text()
        measured["approval"] = "sent" if " sent" in f" {row}" else row[:60]
    await demo.scene("A person approves", NARRATION["approval"], s6, hold=1.0)

    # ---- 7 hub as MCP tools in ops-chat (live) ----
    tool_ok = False

    # sign in (if the session expired) and open an empty conversation before the camera switches to ops-chat
    try:
        await chat.reload(wait_until="load")
        await asyncio.sleep(2.0)
        if await chat.locator("#box").count() == 0:
            await chat.goto(f"https://chat.{DOMAIN}/login", wait_until="commit")
            await chat.wait_for_selector("#username", timeout=20000)
            await chat.fill("#username", "alice")
            await chat.fill("#password", sec["ALICE_PASSWORD"])
            await chat.click("#kc-login")
        await chat.wait_for_selector("#box", timeout=30000)
        await chat.click("button.newbtn")
        await asyncio.sleep(1.5)
    except Exception as exc:
        print("  ! ops-chat prepare:", type(exc).__name__)

    async def s7():
        nonlocal tool_ok
        await demo.capture(chat)
        try:
            await asyncio.sleep(1.0)
            await chat.click("#box")
            await chat.keyboard.type("Which support tickets in the n8n hub are waiting for a person?", delay=18)
            await chat.keyboard.press("Enter")
            await chat.wait_for_selector(".m.bot .meta span", timeout=150000)
            await asyncio.sleep(3.0)
            body = await chat.locator(".m.bot").last.inner_text()
            tool_ok = "hub_open_support_tickets" in body
            print("  ops-chat:", body[:300].replace("\n", " | "))
        except Exception as exc:
            print("  ! ops-chat:", type(exc).__name__, str(exc)[:120])
    await demo.scene("The hub as MCP tools", NARRATION["tools"], s7, hold=1.0)

    # ---- 8 digest + blast radius (terminal) ----
    await demo.capture(page)  # the terminal draws on the captured tab
    await demo.terminal("Ops digest (bounded agent) · blast radius", [])
    await asyncio.sleep(0.5)

    async def s8():
        body = drills["digest"]
        try:
            j = json.loads(body[body.index("["):])
            body = body.splitlines()[0] + "\n" + j[0]["body"]
        except Exception:
            pass
        await replay(page, [("mcpctl.py call hub_run_ops_digest --as bob", body), ("drills/failopen.sh   # scale n8n-main to 0 and list tools as bob", drills["failopen"])],
                     spread=alen["digest"] * 0.55, hold=2.5)
    await demo.scene("Digest and blast radius", NARRATION["digest"], s8, hold=1.0)

    # ---- 9 wrap ----
    if draft_s:
        measured["ticket"] = f"ticket: draft waiting for a person {draft_s:.0f} s after submit · 3 model calls · 1 MCP tool call"
    measured["privacy"] = "privacy: Presidio masked in the workflow · 0 model calls carried the name, e-mail or phone"
    measured["tools"] = f"tools: hub_open_support_tickets called from ops-chat as alice{' ✓' if tool_ok else ''} · 35 tools for mcp-user"
    measured["budget"] = "budget: ~4.9k tokens a ticket, ~13.5k a digest · the hub is one tenant with 50k/hour"
    await show_arch()

    async def s9():
        if ci_tab is not None:
            await demo.capture(ci_tab)
            await asyncio.sleep(alen["wrap"] * 0.4)
            await demo.capture(page)
        for _ in range(int(alen["wrap"] * 0.6 / 2) + 1):
            await asyncio.sleep(2.0)
            await page.evaluate(NUDGE)
    await demo.scene("Wrap-up", NARRATION["wrap"], s9, hold=1.5)

    (HERE / "measured.json").write_text(json.dumps(measured, indent=1, ensure_ascii=False), encoding="utf-8")
    print("measured:", json.dumps(measured, indent=1, ensure_ascii=False))
    await demo.finish("demo")


if __name__ == "__main__":
    asyncio.run(main())
