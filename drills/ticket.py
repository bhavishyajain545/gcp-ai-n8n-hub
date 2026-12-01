"""Open a support ticket through the public n8n form, wait for the agent's draft, optionally approve it.

  python drills/ticket.py --order 42 --message "..." [--approve | --reject] [--headed]
Prints the ticket id, the seconds until the draft was waiting in the inbox, the summary, and the final status.
Needs: playwright (chromium).
"""
from __future__ import annotations

import argparse
import asyncio
import re
import time

from playwright.async_api import async_playwright

DEFAULT_MSG = ("Hi, I am Arjun Nair (arjun.nair1@example.in, +91 94370 48024). My order arrived with a cracked screen protector "
               "and the box was crushed. I would like a refund or a replacement, please. This is the second time!")


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="https://n8n.jainosoft.com")
    ap.add_argument("--name", default="Arjun Nair")
    ap.add_argument("--email", default="arjun.nair1@example.in")
    ap.add_argument("--phone", default="+91 94370 48024")
    ap.add_argument("--order", default="42")
    ap.add_argument("--message", default=DEFAULT_MSG)
    ap.add_argument("--approve", action="store_true")
    ap.add_argument("--reject", action="store_true")
    ap.add_argument("--timeout", type=int, default=240)
    a = ap.parse_args()
    async with async_playwright() as p:
        b = await p.chromium.launch()
        pg = await b.new_page()
        await pg.goto(f"{a.base}/form/support", wait_until="networkidle")
        await pg.get_by_label("Your name").fill(a.name)
        await pg.get_by_label("Email").fill(a.email)
        await pg.get_by_label("Phone (optional)").fill(a.phone)
        await pg.get_by_label("Order number").fill(a.order)
        await pg.get_by_label("How can we help?").fill(a.message)
        t0 = time.time()
        await pg.get_by_role("button", name="Send to support").click()
        await pg.wait_for_timeout(2000)
        before = set()
        url = tid = None
        while time.time() - t0 < a.timeout:
            await pg.goto(f"{a.base}/webhook/inbox", wait_until="load")
            rows = await pg.locator("tr").all_inner_texts()
            for r in rows:
                if f"order #{a.order}" in r and "awaiting approval" in r:
                    m = re.search(r"(T-[A-Z0-9]+)", r)
                    if m and m.group(1) not in before:
                        tid = m.group(1)
            if tid:
                link = pg.locator("tr", has_text=tid).locator("a.b")
                url = await link.get_attribute("href") if await link.count() else None
                break
            await pg.wait_for_timeout(2500)
        took = time.time() - t0
        if not tid:
            print(f"no draft after {took:.0f}s"); await b.close(); return
        print(f"ticket {tid} · order #{a.order} · draft waiting for a person after {took:.1f}s")
        await pg.goto(url, wait_until="networkidle")
        summary = (await pg.inner_text("body")).split("Reply to send")[0].strip().replace("\n", " ")
        print("review:", summary[:400])
        if a.approve or a.reject:
            await pg.locator("select").first.select_option("Send" if a.approve else "Reject")
            await pg.get_by_role("button").last.click()
            await pg.wait_for_timeout(2500)
            await pg.goto(f"{a.base}/webhook/inbox", wait_until="load")
            row = await pg.locator("tr", has_text=tid).inner_text()
            print("status:", "sent" if " sent" in f" {row}" else ("rejected" if "rejected" in row else row[:80]))
        else:
            print("status: awaiting approval (left for the reviewer)")
        await b.close()


if __name__ == "__main__":
    asyncio.run(main())
